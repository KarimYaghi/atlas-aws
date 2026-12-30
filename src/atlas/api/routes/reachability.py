"""Reachability API (spec 3.1.2, Section 2).

POST /accounts/{alias}/reachability evaluates one source→destination query
against the account's latest collected graph and returns the full verdict:
ordered check trace, blockers, unknown reasons, and copy-ready fixes. The
verdict is pinned to the collection it was computed from.

POST /accounts/{alias}/reachability/verify escalates the SAME query to AWS's
VPC Reachability Analyzer for an authoritative verdict (~$0.10/run), mapped
into the same shape. It requires ENI endpoints.
"""

import asyncio
from datetime import UTC, datetime
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import APIRouter, HTTPException

from atlas.analysis.analyzer import ReachabilityAnalyzer, map_analysis_to_verdict
from atlas.analysis.graphindex import GraphIndex
from atlas.analysis.models import NodeRef, ReachabilityQuery, ReachabilityVerdict
from atlas.analysis.reachability import evaluate
from atlas.analysis.resolve import resolve_endpoint
from atlas.api.deps import DbSession
from atlas.aws.sessions import SessionFactory, client_for
from atlas.core.graph import GraphStore
from atlas.core.registry import Account, AccountRegistry

router = APIRouter(tags=["reachability"])

# one process-wide AWS session factory (it caches assumed-role creds internally)
_session_factory = SessionFactory()


@router.post("/accounts/{alias}/reachability")
async def check_reachability(
    alias: str, query: ReachabilityQuery, db: DbSession
) -> ReachabilityVerdict:
    _validate(query)
    await AccountRegistry(db).get(alias)  # 404 on unknown alias
    store = GraphStore(db)
    payload = await store.get_graph(alias)  # raises NoCollectionError → 404
    graph = store.to_networkx(payload)
    return evaluate(
        graph, query, evaluated_at=datetime.now(UTC), collection_id=payload.collection_id
    )


@router.post("/accounts/{alias}/reachability/verify")
async def verify_reachability(
    alias: str, query: ReachabilityQuery, db: DbSession
) -> ReachabilityVerdict:
    _validate(query)
    if query.protocol == "icmp":
        raise HTTPException(
            status_code=422, detail="Reachability Analyzer supports tcp and udp only"
        )
    account = await AccountRegistry(db).get(alias)
    store = GraphStore(db)
    payload = await store.get_graph(alias)
    idx = GraphIndex(store.to_networkx(payload))

    src_eni, src_region, src_ref = _eni_endpoint(idx, query.source_id)
    dst_eni, _dst_region, dst_ref = _eni_endpoint(idx, query.destination_id)
    if src_eni is None:
        raise HTTPException(status_code=422, detail=f"{query.source_id} has no ENI to analyze")
    if dst_eni is None:
        raise HTTPException(
            status_code=422, detail=f"{query.destination_id} has no ENI to analyze"
        )

    region = src_region or (account.regions[0] if account.regions else "us-east-1")
    try:
        analysis = await asyncio.get_running_loop().run_in_executor(
            None, run_network_insights, account, region, src_eni, dst_eni, query
        )
    except (ClientError, BotoCoreError) as err:
        # e.g. NetworkInsights.AccessDenied: the role also needs tiros:CreateQuery
        # (see iam/atlas-readonly-role.json) — surface the AWS message, not a 500
        raise HTTPException(
            status_code=502, detail=f"Reachability Analyzer call failed: {err}"
        ) from err
    return map_analysis_to_verdict(
        analysis,
        source=src_ref,
        destination=dst_ref,
        protocol=query.protocol,
        port=query.port,
        evaluated_at=datetime.now(UTC),
        collection_id=payload.collection_id,
    )


def run_network_insights(
    account: Account, region: str, source_eni: str, dest_eni: str, query: ReachabilityQuery
) -> dict[str, Any]:
    """Blocking AWS orchestration — called in a thread. Monkeypatched in tests."""
    session = _session_factory.get_session(account, region)
    ec2 = client_for(session, "ec2")
    analyzer = ReachabilityAnalyzer(ec2)
    return analyzer.run(source_eni, dest_eni, query.protocol, query.port)


def _eni_endpoint(
    idx: GraphIndex, node_id: str
) -> tuple[str | None, str | None, NodeRef]:
    res = resolve_endpoint(idx, node_id)
    for point in res.points:
        if point.kind == "eni":
            return _short(point.node_id), point.region, res.ref
    return None, None, res.ref


def _short(node_id: str) -> str:
    return node_id.rsplit("/", 1)[-1]


def _validate(query: ReachabilityQuery) -> None:
    if query.protocol in ("tcp", "udp"):
        if query.port is None:
            raise HTTPException(status_code=422, detail=f"port is required for {query.protocol}")
        if not 0 <= query.port <= 65535:
            raise HTTPException(status_code=422, detail="port must be between 0 and 65535")
