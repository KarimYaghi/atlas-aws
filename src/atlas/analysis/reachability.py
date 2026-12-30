"""Static reachability engine (spec Section 2).

`evaluate(graph, query)` is a pure function over the loaded graph: it resolves
both endpoints, then for every (source point, destination point) pair walks an
ordered check pipeline — VPC path, routes (both directions), security groups
(both sides), NACLs (four legs) — and assembles a verdict with the full trace,
the blockers, and copy-ready fixes.

Honesty rule (spec Section 1): a check we cannot decide from collected data is
`unknown` with a named reason. Nothing here turns an unknown into `reachable`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from ipaddress import IPv4Network

import networkx as nx

from atlas.analysis.fixes import build_fixes
from atlas.analysis.graphindex import GraphIndex
from atlas.analysis.ipam import longest_prefix_match, parse_network
from atlas.analysis.models import (
    CheckResult,
    EndpointResolution,
    Fix,
    NetworkPoint,
    NodeRef,
    ReachabilityQuery,
    ReachabilityVerdict,
    UnknownReason,
)
from atlas.analysis.nacl import nacl_checks
from atlas.analysis.resolve import resolve_endpoint, vpc_cidrs
from atlas.analysis.sg import sg_egress_check, sg_ingress_check
from atlas.core.schema import RelationType as R

ACTIVE = "active"


@dataclass
class PairResult:
    src: NetworkPoint
    dst: NetworkPoint
    checks: list[CheckResult] = field(default_factory=list)

    def add(self, check: CheckResult) -> None:
        self.checks.append(check)

    @property
    def blockers(self) -> list[CheckResult]:
        return [c for c in self.checks if c.status == "fail"]

    @property
    def unknowns(self) -> list[CheckResult]:
        return [c for c in self.checks if c.status == "unknown"]

    @property
    def status(self) -> str:
        if self.blockers:
            return "blocked"
        if self.unknowns:
            return "unknown"
        return "reachable"

    @property
    def progress(self) -> int:
        return sum(1 for c in self.checks if c.status == "pass")


def evaluate(
    graph: nx.MultiDiGraph[str],
    query: ReachabilityQuery,
    *,
    evaluated_at: datetime,
    collection_id: str,
) -> ReachabilityVerdict:
    idx = GraphIndex(graph)
    src_res = resolve_endpoint(idx, query.source_id)
    dst_res = resolve_endpoint(idx, query.destination_id)

    hard = _hard_unknown(src_res, dst_res, evaluated_at, collection_id, query)
    if hard is not None:
        return hard

    pairs = [
        _evaluate_pair(idx, s, d, query)
        for s in src_res.points
        for d in dst_res.points
    ]
    return _assemble(idx, pairs, src_res.ref, dst_res.ref, query, evaluated_at, collection_id)


# ---------------------------------------------------------------------------
# endpoint-level short circuits
# ---------------------------------------------------------------------------


def _hard_unknown(
    src: EndpointResolution,
    dst: EndpointResolution,
    evaluated_at: datetime,
    collection_id: str,
    query: ReachabilityQuery,
) -> ReachabilityVerdict | None:
    for res in (src, dst):
        if res.unknown_reason is not None:
            return _verdict(
                "unknown",
                src.ref,
                dst.ref,
                query,
                evaluated_at,
                collection_id,
                checks=[
                    CheckResult(
                        check="resolve",
                        status="unknown",
                        detail=res.unknown_detail,
                        evidence={"reason": res.unknown_reason.value},
                    )
                ],
                unknowns=[res.unknown_reason.value],
            )
    if not src.points or not dst.points:
        return _verdict(
            "unknown",
            src.ref,
            dst.ref,
            query,
            evaluated_at,
            collection_id,
            unknowns=[UnknownReason.ENDPOINT_UNRESOLVED.value],
        )

    src_regions = {p.region for p in src.points if not p.is_cidr and p.region}
    dst_regions = {p.region for p in dst.points if not p.is_cidr and p.region}
    src_accts = {p.account_id for p in src.points if not p.is_cidr and p.account_id}
    dst_accts = {p.account_id for p in dst.points if not p.is_cidr and p.account_id}
    if (src_regions and dst_regions and src_regions.isdisjoint(dst_regions)) or (
        src_accts and dst_accts and src_accts.isdisjoint(dst_accts)
    ):
        return _verdict(
            "unknown",
            src.ref,
            dst.ref,
            query,
            evaluated_at,
            collection_id,
            checks=[
                CheckResult(
                    check="scope",
                    status="unknown",
                    detail="source and destination are in different regions or accounts",
                    evidence={
                        "source_regions": sorted(src_regions),
                        "dest_regions": sorted(dst_regions),
                    },
                )
            ],
            unknowns=[UnknownReason.CROSS_REGION_OR_ACCOUNT.value],
        )
    return None


# ---------------------------------------------------------------------------
# per-pair pipeline
# ---------------------------------------------------------------------------


def _evaluate_pair(
    idx: GraphIndex, src: NetworkPoint, dst: NetworkPoint, query: ReachabilityQuery
) -> PairResult:
    pair = PairResult(src=src, dst=dst)
    vpc = _vpc_path_check(idx, src, dst)
    pair.add(vpc)
    pcx_id = vpc.evidence.get("peering_id")

    for name, frm, to in (("route_forward", src, dst), ("route_return", dst, src)):
        gate = _route_gate(vpc, name)
        pair.add(gate if gate is not None else _route_check(idx, frm, to, name, pcx_id))

    # SGs and NACLs are evaluated regardless of routing outcome — advisory mode
    # surfaces every problem, not just the first (spec 2.2).
    pair.add(sg_egress_check(idx, src, dst, query))
    pair.add(sg_ingress_check(idx, src, dst, query))
    for leg in nacl_checks(idx, src, dst, query):
        pair.add(leg)
    return pair


def _route_gate(vpc: CheckResult, check_name: str) -> CheckResult | None:
    """Routing can only be judged once a VPC path exists. If the VPC-path check
    was unknown (e.g. TGW), routing inherits that unknown rather than inventing a
    no-route blocker; if it hard-failed (no path), routing is moot → skipped."""
    if vpc.status == "unknown":
        return CheckResult(
            check=check_name,
            status="unknown",
            detail=f"routing not evaluated: {vpc.detail}",
            evidence={"reason": vpc.evidence.get("reason")},
        )
    if vpc.status == "fail":
        return CheckResult(
            check=check_name,
            status="skipped",
            detail="routing not evaluated: no VPC path between the endpoints",
        )
    return None


def _vpc_path_check(
    idx: GraphIndex, src: NetworkPoint, dst: NetworkPoint
) -> CheckResult:
    if src.is_cidr or dst.is_cidr:
        return CheckResult(
            check="vpc_path",
            status="skipped",
            detail="one endpoint is a CIDR (outside any VPC); VPC-path check does not apply",
        )
    if not src.vpc_id or not dst.vpc_id:
        return CheckResult(
            check="vpc_path",
            status="unknown",
            detail="could not place one endpoint in a VPC from collected data",
            evidence={"reason": UnknownReason.ENDPOINT_UNRESOLVED.value},
        )
    if src.vpc_id == dst.vpc_id:
        return CheckResult(
            check="vpc_path",
            status="pass",
            detail=f"both endpoints are in the same VPC ({idx.name(src.vpc_id)})",
            evidence={"vpc_id": src.vpc_id},
        )

    # different VPCs → need an active peering connection
    for edge in idx.out(src.vpc_id, R.PEERED_WITH):
        if edge.target != dst.vpc_id:
            continue
        status = str(edge.props.get("status", "")).lower()
        peering_id = edge.props.get("peering_id")
        if status == ACTIVE:
            return CheckResult(
                check="vpc_path",
                status="pass",
                detail=f"VPCs are peered via {peering_id} (active); routes must traverse it",
                evidence={"peering_id": peering_id, "vpc_path": "peering"},
            )
        return CheckResult(
            check="vpc_path",
            status="fail",
            detail=f"peering {peering_id} between the VPCs is {status or 'not active'}",
            evidence={"peering_id": peering_id, "status": status, "blocker": "no_vpc_path"},
        )

    if _has_tgw_attachment(idx, src.vpc_id) or _has_tgw_attachment(idx, dst.vpc_id):
        return CheckResult(
            check="vpc_path",
            status="unknown",
            detail="VPCs are joined by a transit gateway; TGW route tables are not collected",
            evidence={"reason": UnknownReason.TGW_ROUTE_TABLES_NOT_COLLECTED.value},
        )
    return CheckResult(
        check="vpc_path",
        status="fail",
        detail=f"no peering or gateway connects {idx.name(src.vpc_id)} and {idx.name(dst.vpc_id)}",
        evidence={"blocker": "no_vpc_path"},
    )


def _has_tgw_attachment(idx: GraphIndex, vpc_id: str) -> bool:
    return any(
        idx.resource_type(e.source) == "tgw-attachment"
        for e in idx.inn(vpc_id, R.ATTACHED_TO)
    )


def _route_check(
    idx: GraphIndex,
    frm: NetworkPoint,
    to: NetworkPoint,
    check_name: str,
    pcx_id: str | None,
) -> CheckResult:
    if frm.is_cidr or to.is_cidr:
        return CheckResult(
            check=check_name,
            status="skipped",
            detail="CIDR endpoint has no route table to evaluate",
        )
    if not frm.subnet_id:
        return CheckResult(
            check=check_name,
            status="unknown",
            detail="source subnet unknown; cannot evaluate routing",
            evidence={"reason": UnknownReason.ENDPOINT_UNRESOLVED.value},
        )
    target_net = _representative_net(to)
    if target_net is None:
        return CheckResult(
            check=check_name,
            status="unknown",
            detail=f"no IP known for {to.label}; cannot match a route",
            evidence={"reason": UnknownReason.NO_IP_KNOWN.value},
        )

    rtb = _route_table_for(idx, frm.subnet_id)
    routes: list[tuple[str, dict[str, str | None]]] = []
    if rtb is not None:
        for edge in idx.out(rtb, R.ROUTES_TO):
            cidr = edge.props.get("destination_cidr")
            if cidr:
                routes.append(
                    (str(cidr), {"target": edge.target, "state": edge.props.get("state")})
                )
    # synthesize the implicit local route(s) — not stored as ROUTES_TO edges
    for cidr in vpc_cidrs(idx, frm.vpc_id) if frm.vpc_id else []:
        routes.append((cidr, {"target": "local", "state": ACTIVE}))

    winner = longest_prefix_match(target_net, routes)
    rtb_name = idx.name(rtb) if rtb else "(no route table)"
    if winner is None:
        return CheckResult(
            check=check_name,
            status="fail",
            detail=f"no route to {target_net} in route table {rtb_name}",
            evidence={"route_table": rtb, "target": str(target_net), "blocker": "no_route"},
        )

    cidr, meta = winner
    tgt = meta["target"] or ""
    state = meta["state"]
    ev = {"route_table": rtb, "destination_cidr": cidr, "route_target": tgt, "state": state}
    if state and state != ACTIVE:
        return CheckResult(
            check=check_name,
            status="fail",
            detail=f"route for {cidr} is a blackhole (state {state}) in {rtb_name}",
            evidence={**ev, "blocker": "route_blackhole"},
        )

    return _classify_route_winner(idx, check_name, cidr, tgt, frm, to, pcx_id, ev, rtb_name)


def _classify_route_winner(
    idx: GraphIndex,
    check_name: str,
    cidr: str,
    tgt: str,
    frm: NetworkPoint,
    to: NetworkPoint,
    pcx_id: str | None,
    ev: dict[str, str | None],
    rtb_name: str,
) -> CheckResult:
    if tgt == "local":
        return CheckResult(
            check=check_name,
            status="pass",
            detail=f"local route {cidr} reaches {to.label} inside the VPC",
            evidence=ev,
        )
    ttype = idx.resource_type(tgt)
    if ttype == "vpc-peering":
        edge_pcx = _peering_id_between(idx, frm.vpc_id, to.vpc_id)
        if edge_pcx and (pcx_id is None or edge_pcx == pcx_id) and pcx_id in (None, edge_pcx):
            return CheckResult(
                check=check_name,
                status="pass",
                detail=f"route {cidr} → peering {idx.name(tgt)} reaches {to.label}",
                evidence=ev,
            )
        return CheckResult(
            check=check_name,
            status="fail",
            detail=f"route {cidr} points at peering {idx.name(tgt)}, "
            f"which does not connect these VPCs",
            evidence={**ev, "blocker": "route_wrong_peer"},
        )
    if ttype == "eni":
        return CheckResult(
            check=check_name,
            status="pass",
            detail=f"route {cidr} → ENI {idx.name(tgt)} (appliance route, assumed forwarding)",
            evidence=ev,
        )
    if ttype in ("internet-gateway", "nat-gateway", "vpn-gateway"):
        return CheckResult(
            check=check_name,
            status="fail",
            detail=f"most-specific route for {to.label} is {cidr} → {idx.name(tgt)}; "
            f"there is no route to the target's VPC in {rtb_name}",
            evidence={**ev, "blocker": "no_route"},
        )
    if ttype == "transit-gateway" or (tgt and "transit-gateway" in tgt):
        return CheckResult(
            check=check_name,
            status="unknown",
            detail=f"route {cidr} → transit gateway; TGW route tables are not collected",
            evidence={**ev, "reason": UnknownReason.TGW_ROUTE_TABLES_NOT_COLLECTED.value},
        )
    return CheckResult(
        check=check_name,
        status="pass",
        detail=f"route {cidr} → {idx.name(tgt)} reaches {to.label}",
        evidence=ev,
    )


def _route_table_for(idx: GraphIndex, subnet_id: str) -> str | None:
    tables = [
        e
        for e in idx.out(subnet_id, R.ASSOCIATED_WITH)
        if idx.resource_type(e.target) == "route-table"
    ]
    if not tables:
        return None
    explicit = [e for e in tables if e.props.get("association_type") == "explicit"]
    return (explicit or tables)[0].target


def _peering_id_between(idx: GraphIndex, vpc_a: str | None, vpc_b: str | None) -> str | None:
    if not vpc_a or not vpc_b:
        return None
    for edge in idx.out(vpc_a, R.PEERED_WITH):
        if edge.target == vpc_b:
            pid = edge.props.get("peering_id")
            return str(pid) if pid else None
    return None


def _representative_net(point: NetworkPoint) -> IPv4Network | None:
    for addr in point.addresses:
        net = parse_network(addr)
        if net is not None:
            return net
    return None


# ---------------------------------------------------------------------------
# verdict assembly
# ---------------------------------------------------------------------------


def _assemble(
    idx: GraphIndex,
    pairs: list[PairResult],
    src_ref: NodeRef,
    dst_ref: NodeRef,
    query: ReachabilityQuery,
    evaluated_at: datetime,
    collection_id: str,
) -> ReachabilityVerdict:
    def report(verdict: str, pair: PairResult) -> ReachabilityVerdict:
        return _from_pair(idx, verdict, pair, src_ref, dst_ref, query, evaluated_at, collection_id)

    reachable = [p for p in pairs if p.status == "reachable"]
    if reachable:
        return report("reachable", max(reachable, key=lambda p: p.progress))

    unknowns = [p for p in pairs if p.status == "unknown"]
    if unknowns:
        return report("unknown", max(unknowns, key=lambda p: p.progress))

    # all blocked → report the pair that made the most progress (most informative)
    return report("blocked", max(pairs, key=lambda p: p.progress))


def _from_pair(
    idx: GraphIndex,
    verdict: str,
    pair: PairResult,
    src_ref: NodeRef,
    dst_ref: NodeRef,
    query: ReachabilityQuery,
    evaluated_at: datetime,
    collection_id: str,
) -> ReachabilityVerdict:
    unknown_codes: list[str] = []
    for c in pair.unknowns:
        reason = c.evidence.get("reason")
        if reason and reason not in unknown_codes:
            unknown_codes.append(str(reason))
    fixes = build_fixes(idx, pair.src, pair.dst, pair.blockers, query) if pair.blockers else []
    return _verdict(
        verdict,
        src_ref,
        dst_ref,
        query,
        evaluated_at,
        collection_id,
        checks=pair.checks,
        blockers=pair.blockers,
        unknowns=unknown_codes,
        fixes=fixes,
    )


def _verdict(
    verdict: str,
    src_ref: NodeRef,
    dst_ref: NodeRef,
    query: ReachabilityQuery,
    evaluated_at: datetime,
    collection_id: str,
    *,
    checks: list[CheckResult] | None = None,
    blockers: list[CheckResult] | None = None,
    unknowns: list[str] | None = None,
    fixes: list[Fix] | None = None,
) -> ReachabilityVerdict:
    return ReachabilityVerdict(
        verdict=verdict,
        source=src_ref,
        destination=dst_ref,
        protocol=query.protocol,
        port=query.port,
        checks=checks or [],
        blockers=blockers or [],
        unknowns=unknowns or [],
        fixes=fixes or [],
        evaluated_at=evaluated_at,
        collection_id=collection_id,
    )
