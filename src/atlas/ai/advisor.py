"""Advisor recommendation engine (spec Section 3).

For a collection we build three lens-specific graph extracts in deterministic
Python (cost / optimization / cleansing), inject real prices where the pricing
cache has them, then make ONE strict-JSON LLM call per lens. The model's output
is parsed defensively (strip fences → json → validate with Pydantic → drop
invalid) and stored, deduped by (account, lens, title, resource set) across runs
with a carried first_seen.
"""

from __future__ import annotations

import json
import uuid
from collections import defaultdict
from datetime import UTC, datetime
from typing import Any, Literal, Protocol

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from atlas.ai.budget import TokenLedger
from atlas.ai.pricing import PricingService
from atlas.core.graph import GraphPayload, GraphStore
from atlas.core.schema import Edge, Node
from atlas.db.models import RecommendationRow
from atlas.logging import get_logger

log = get_logger(__name__)

LENSES = ("cost", "optimization", "cleansing")
EXTRACT_CAP = 30_000
HOURS_PER_MONTH = 730
OLD_GENERATIONS = ("t2", "m3", "m4", "c3", "c4", "r3", "r4", "i2")

Severity = Literal["high", "medium", "low"]


class Recommendation(BaseModel):
    title: str
    category: str
    severity: Severity
    resource_ids: list[str] = Field(default_factory=list)
    rationale: str
    action_cli: str | None = None
    monthly_estimate_usd: float | None = None
    estimate: bool = False


class _Create(Protocol):
    async def create(self, **kwargs: Any) -> Any: ...


class LlmCreateClient(Protocol):
    @property
    def messages(self) -> _Create: ...


# --- deterministic extracts -------------------------------------------------


class _Index:
    def __init__(self, payload: GraphPayload) -> None:
        self.by_id: dict[str, Node] = {n.id: n for n in payload.nodes}
        self.by_type: dict[str, list[Node]] = defaultdict(list)
        for n in payload.nodes:
            self.by_type[n.resource_type].append(n)
        self.out: dict[tuple[str, str], list[Edge]] = defaultdict(list)
        self.inn: dict[tuple[str, str], list[Edge]] = defaultdict(list)
        for e in payload.edges:
            self.out[(e.source_id, e.relation.value)].append(e)
            self.inn[(e.target_id, e.relation.value)].append(e)

    def out_edges(self, node_id: str, relation: str) -> list[Edge]:
        return self.out.get((node_id, relation), [])

    def in_edges(self, node_id: str, relation: str) -> list[Edge]:
        return self.inn.get((node_id, relation), [])


async def build_cost_extract(idx: _Index, pricing: PricingService) -> dict[str, Any]:
    instances = [
        {"id": n.id, "name": n.name, "type": n.properties.get("InstanceType"), "state": n.state}
        for n in idx.by_type.get("instance", [])
    ]
    volumes: list[dict[str, Any]] = []
    for n in idx.by_type.get("volume", []):
        attached = bool(idx.out_edges(n.id, "ATTACHED_TO")) or n.state == "in-use"
        vtype = n.properties.get("VolumeType")
        size = n.properties.get("Size")
        item: dict[str, Any] = {"id": n.id, "name": n.name, "type": vtype,
                                "size_gb": size, "attached": attached}
        if vtype == "gp2" and isinstance(size, int):
            savings = await _gp2_to_gp3_savings(pricing, n.region, size)
            if savings is not None:
                item["gp2_to_gp3_monthly_savings_usd"] = savings
        volumes.append(item)
    eips = [
        {"id": n.id, "name": n.name, "public_ip": n.properties.get("PublicIp"),
         "attached": _eip_attached(idx, n)}
        for n in idx.by_type.get("eip", [])
    ]
    snapshots = [
        {"id": n.id, "name": n.name, "size_gb": n.properties.get("VolumeSize"),
         "age_days": _age_days(n.properties.get("StartTime"))}
        for n in idx.by_type.get("snapshot", [])
    ]
    nats: list[dict[str, Any]] = []
    for n in idx.by_type.get("nat-gateway", []):
        item = {"id": n.id, "name": n.name, "state": n.state}
        monthly = await _nat_monthly(pricing, n.region)
        if monthly is not None:
            item["monthly_usd"] = monthly
        nats.append(item)
    return _cap({
        "instances": instances, "volumes": volumes, "elastic_ips": eips,
        "snapshots": snapshots, "nat_gateways": nats,
    })


def build_optimization_extract(idx: _Index) -> dict[str, Any]:
    rds = [
        {"id": n.id, "name": n.name, "class": n.properties.get("DBInstanceClass"),
         "engine": n.properties.get("Engine"), "multi_az": n.properties.get("MultiAZ")}
        for n in idx.by_type.get("db-instance", [])
    ]
    asgs = [
        {"id": n.id, "name": n.name, "min": n.properties.get("MinSize"),
         "max": n.properties.get("MaxSize"), "desired": n.properties.get("DesiredCapacity")}
        for n in idx.by_type.get("auto-scaling-group", [])
    ]
    old_gen = [
        {"id": n.id, "name": n.name, "type": t}
        for n in idx.by_type.get("instance", [])
        if isinstance(t := n.properties.get("InstanceType"), str)
        and t.split(".")[0] in OLD_GENERATIONS
    ]
    spofs: list[dict[str, Any]] = []
    for n in idx.by_type.get("target-group", []):
        healthy = [
            e for e in idx.out_edges(n.id, "TARGETS")
            if e.properties.get("health_state") == "healthy"
        ]
        if len(healthy) == 1:
            spofs.append({"id": n.id, "name": n.name, "healthy_targets": 1})
    return _cap({
        "rds_instances": rds, "auto_scaling_groups": asgs,
        "old_generation_instances": old_gen, "single_points_of_failure": spofs,
    })


def build_cleansing_extract(idx: _Index) -> dict[str, Any]:
    unattached_vols = [
        {"id": n.id, "name": n.name, "size_gb": n.properties.get("Size")}
        for n in idx.by_type.get("volume", [])
        if not idx.out_edges(n.id, "ATTACHED_TO") and n.state != "in-use"
    ]
    unassoc_eips = [
        {"id": n.id, "name": n.name, "public_ip": n.properties.get("PublicIp")}
        for n in idx.by_type.get("eip", [])
        if not _eip_attached(idx, n)
    ]
    empty_tgs = [
        {"id": n.id, "name": n.name}
        for n in idx.by_type.get("target-group", [])
        if not idx.out_edges(n.id, "TARGETS")
    ]
    empty_asgs = [
        {"id": n.id, "name": n.name}
        for n in idx.by_type.get("auto-scaling-group", [])
        if not idx.in_edges(n.id, "MEMBER_OF")
    ]
    referenced_sgs = _referenced_sgs(idx)
    unref_sgs = [
        {"id": n.id, "name": n.name}
        for n in idx.by_type.get("security-group", [])
        if n.id not in referenced_sgs and n.name != "default"
    ]
    old_snaps = [
        {"id": n.id, "name": n.name, "age_days": age}
        for n in idx.by_type.get("snapshot", [])
        if (age := _age_days(n.properties.get("StartTime"))) is not None and age > 90
    ]
    untagged = [
        {"id": n.id, "name": n.name, "type": f"{n.service}:{n.resource_type}"}
        for n in idx.by_id.values()
        if n.resource_type in ("instance", "volume", "db-instance", "load-balancer")
        and not n.tags
    ]
    return _cap({
        "unattached_volumes": unattached_vols, "unassociated_eips": unassoc_eips,
        "empty_target_groups": empty_tgs, "empty_auto_scaling_groups": empty_asgs,
        "unreferenced_security_groups": unref_sgs, "snapshots_over_90d": old_snaps,
        "untagged_resources": untagged,
    })


# --- LLM pass ---------------------------------------------------------------


_LENS_GOAL = {
    "cost": "Find concrete cost-savings opportunities (idle/oversized/legacy resources).",
    "optimization": "Find reliability/optimization improvements (single points of failure, "
                    "missing Multi-AZ, old instance generations).",
    "cleansing": "Find unused/orphaned resources safe to remove or tag.",
}

_SYSTEM = (
    "You are ATLAS Advisor. You receive a JSON extract of one AWS account's resources for a "
    "single lens. Return ONLY a JSON array (no prose, no markdown fences) of recommendation "
    "objects with keys: title, category, severity (high|medium|low), resource_ids (array of the "
    "node ids this applies to, taken verbatim from the extract), rationale, action_cli (an exact "
    "aws-cli command for a human to run, or null), monthly_estimate_usd (number or null). "
    "Only cite resource ids present in the extract. When the extract already carries a computed "
    "USD figure for an item, use it as monthly_estimate_usd rather than inventing one. Return [] "
    "if there is nothing actionable."
)


async def run_lens(
    client: LlmCreateClient, model: str, lens: str, extract: dict[str, Any], max_tokens: int
) -> tuple[list[Recommendation], int, int]:
    user = f"Lens: {lens}. Goal: {_LENS_GOAL[lens]}\n\nExtract:\n{json.dumps(extract)}"
    message = await client.messages.create(
        model=model,
        max_tokens=max_tokens,
        system=_SYSTEM,
        messages=[{"role": "user", "content": user}],
    )
    text = _first_text(message)
    recs = _parse(text, lens)
    usage = getattr(message, "usage", None)
    return recs, int(getattr(usage, "input_tokens", 0) or 0), int(
        getattr(usage, "output_tokens", 0) or 0
    )


def _parse(text: str, lens: str) -> list[Recommendation]:
    body = _strip_fences(text)
    try:
        raw = json.loads(body)
    except (json.JSONDecodeError, ValueError):
        log.warning("advisor_parse_failed", lens=lens, sample=body[:200])
        return []
    if not isinstance(raw, list):
        return []
    out: list[Recommendation] = []
    for item in raw:
        try:
            out.append(Recommendation.model_validate(item))
        except ValidationError as err:
            log.warning("advisor_item_invalid", lens=lens, error=str(err))
    return out


# --- orchestration + storage ------------------------------------------------


class Advisor:
    def __init__(
        self, db: AsyncSession, client: LlmCreateClient, pricing: PricingService,
        *, model: str, max_tokens_per_turn: int,
    ) -> None:
        self._db = db
        self._client = client
        self._pricing = pricing
        self._model = model
        self._max_tokens = max_tokens_per_turn

    async def advise(self, alias: str) -> dict[str, Any]:
        store = GraphStore(self._db)
        payload = await store.get_graph(alias)
        idx = _Index(payload)
        extracts = {
            "cost": await build_cost_extract(idx, self._pricing),
            "optimization": build_optimization_extract(idx),
            "cleansing": build_cleansing_extract(idx),
        }
        ledger = TokenLedger(self._db)
        counts: dict[str, int] = {}
        total_in = total_out = 0
        for lens in LENSES:
            recs, tin, tout = await run_lens(
                self._client, self._model, lens, extracts[lens], self._max_tokens
            )
            total_in += tin
            total_out += tout
            await self._store(alias, payload.collection_id, lens, recs)
            counts[lens] = len(recs)
        await ledger.record("advisor", total_in, total_out)
        return {"collection_id": payload.collection_id, "counts": counts}

    async def _store(
        self, alias: str, collection_id: str, lens: str, recs: list[Recommendation]
    ) -> None:
        for rec in recs:
            key = _dedup_key(lens, rec)
            existing = (
                await self._db.scalars(
                    select(RecommendationRow).where(
                        RecommendationRow.account_alias == alias,
                        RecommendationRow.lens == lens,
                        RecommendationRow.dedup_key == key,
                    )
                )
            ).first()
            payload = rec.model_dump()
            now = datetime.now(UTC)
            if existing is None:
                self._db.add(RecommendationRow(
                    id=str(uuid.uuid4()), collection_id=collection_id, account_alias=alias,
                    lens=lens, dedup_key=key, payload=payload, first_seen=now, created_at=now,
                ))
            else:  # carry first_seen, refresh the rest
                existing.collection_id = collection_id
                existing.payload = payload
                existing.created_at = now
        await self._db.commit()


# --- helpers ----------------------------------------------------------------


async def _gp2_to_gp3_savings(pricing: PricingService, region: str, size: int) -> float | None:
    gp2 = await pricing.get_ebs_price("gp2", region)
    gp3 = await pricing.get_ebs_price("gp3", region)
    if gp2 is None or gp3 is None:
        return None
    return round((gp2 - gp3) * size, 2)


async def _nat_monthly(pricing: PricingService, region: str) -> float | None:
    hourly = await pricing.get_nat_price(region)
    return round(hourly * HOURS_PER_MONTH, 2) if hourly is not None else None


def _eip_attached(idx: _Index, node: Node) -> bool:
    if node.properties.get("AssociationId") or node.properties.get("NetworkInterfaceId"):
        return True
    return bool(idx.out_edges(node.id, "ATTACHED_TO"))


def _referenced_sgs(idx: _Index) -> set[str]:
    referenced: set[str] = set()
    for (target, rel), edges in idx.inn.items():
        if rel == "SECURED_BY" and edges:
            referenced.add(target)
    for (_src, rel), edges in idx.out.items():
        if rel == "ALLOWS":
            for e in edges:
                referenced.add(e.source_id)
                referenced.add(e.target_id)
    return referenced


def _age_days(start: Any) -> int | None:
    if not isinstance(start, str):
        return None
    try:
        dt = datetime.fromisoformat(start.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return (datetime.now(UTC) - dt).days


def _cap(extract: dict[str, Any]) -> dict[str, Any]:
    while len(json.dumps(extract)) > EXTRACT_CAP:
        longest = max(extract, key=lambda k: len(extract[k]) if isinstance(extract[k], list) else 0)
        if not isinstance(extract[longest], list) or not extract[longest]:
            break
        extract[longest] = extract[longest][: max(1, len(extract[longest]) // 2)]
        extract[f"_{longest}_truncated"] = True
    return extract


def _dedup_key(lens: str, rec: Recommendation) -> str:
    return f"{lens}|{rec.title.strip().lower()}|{','.join(sorted(rec.resource_ids))}"


def _strip_fences(text: str) -> str:
    body = text.strip()
    if body.startswith("```"):
        body = body.split("\n", 1)[-1] if "\n" in body else body
        if body.endswith("```"):
            body = body[: body.rfind("```")]
    return body.strip()


def _first_text(message: Any) -> str:
    for block in getattr(message, "content", []) or []:
        if getattr(block, "type", None) == "text":
            return str(getattr(block, "text", ""))
        if isinstance(block, dict) and block.get("type") == "text":
            return str(block.get("text", ""))
    return ""
