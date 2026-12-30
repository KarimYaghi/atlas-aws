"""Services matrix API (Phase 5, spec Section 4).

GET /accounts/{alias}/services — per service, per region: probe status +
graph-derived severity + whether enablement is available (and if not, WHY).
Read-only: probe data comes from the latest collection's service-status nodes,
never from live AWS calls in the request path.
"""

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter

from atlas.ai.pricing import PricingService, build_pricing_client
from atlas.api.deps import DbSession
from atlas.core.graph import GraphStore
from atlas.core.registry import AccountRegistry
from atlas.enablement.assess import ServiceCell, assess_cell, region_counts
from atlas.enablement.definitions import DEFINITIONS
from atlas.enablement.probes import SERVICE_KEYS, ProbeResult

router = APIRouter(tags=["services"])

_pricing_client = build_pricing_client()


@router.get("/accounts/{alias}/services")
async def services_matrix(alias: str, db: DbSession) -> dict[str, Any]:
    account = await AccountRegistry(db).get(alias)  # 404 on unknown alias
    store = GraphStore(db)
    payload = await store.get_graph(alias)  # 404 when no collection yet

    # probe results from the latest collection's service-status nodes
    probes: dict[tuple[str, str], ProbeResult] = {}
    for node in payload.nodes:
        if node.resource_type != "service-status":
            continue
        probe = ProbeResult.model_validate(node.properties)
        probes[(probe.service_key, node.region)] = probe

    regions = account.regions or sorted(
        {n.region for n in payload.nodes if n.region and n.region != "global"}
    )
    role_deployed = account.enablement_role_arn is not None
    pricing = PricingService(db, _pricing_client)

    services: list[dict[str, Any]] = []
    for key in SERVICE_KEYS:
        definition = DEFINITIONS[key]
        cells: dict[str, ServiceCell] = {}
        for region in regions:
            probe = probes.get((key, region)) or ProbeResult(
                service_key=key,
                region=region,
                status="unknown",
                detail=(
                    "no service-status data in the latest collection — run a new "
                    "collection to detect"
                ),
                probe_error="not_collected",
            )
            counts = region_counts(payload.nodes, region)
            dependency_status: dict[str, str] = {
                dep: (dep_probe.status if (dep_probe := probes.get((dep, region))) else "unknown")
                for dep in definition.depends_on
            }
            cell = assess_cell(
                probe,
                counts,
                enablement_role_deployed=role_deployed,
                dependency_status=dependency_status,
            )
            # cost range only where it can be honestly based on the graph
            if cell.status == "disabled" and definition.cost_estimate is not None:
                cell.cost_estimate = await definition.cost_estimate(pricing, region, counts)
            cells[region] = cell

        services.append(
            {
                "key": key,
                "display_name": definition.display_name,
                "impact_if_enabled": definition.impact_if_enabled,
                "risk_if_not_enabled": definition.risk_if_not_enabled,
                "cost_model": definition.cost_model,
                "docs_url": definition.docs_url,
                "depends_on": definition.depends_on,
                "fields": [f.model_dump() for f in definition.fields],
                "cells": {r: c.model_dump() for r, c in cells.items()},
            }
        )

    return {
        "account": alias,
        "collection_id": payload.collection_id,
        "generated_at": datetime.now(UTC).isoformat(),
        "enablement_role_deployed": role_deployed,
        "regions": regions,
        "services": services,
    }
