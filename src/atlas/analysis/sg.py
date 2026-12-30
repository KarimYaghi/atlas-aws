"""Security-group evaluation (spec 3.2.2 step 3).

Stateful: only the forward direction needs a rule; return traffic is implicit.
Two checks per pair — source egress and destination ingress — each satisfied if
ANY of that side's SGs has a matching rule to/from the other side (an SG peer or
a CIDR containing the other side's IP). A rule that references a managed prefix
list can't be resolved from collected data: if it's the only thing that could
match, the check degrades to UNKNOWN rather than a false BLOCKED.
"""

from __future__ import annotations

from typing import Any

from atlas.analysis.graphindex import GraphIndex
from atlas.analysis.ipam import cidr_contains, parse_network
from atlas.analysis.models import CheckResult, NetworkPoint, ReachabilityQuery, UnknownReason
from atlas.core.schema import RelationType as R

_PROTO_NUM = {"6": "tcp", "17": "udp", "1": "icmp", "58": "icmp"}


def sg_egress_check(
    idx: GraphIndex, src: NetworkPoint, dst: NetworkPoint, query: ReachabilityQuery
) -> CheckResult:
    if src.is_cidr:
        return _skip("sg_egress", "source is a CIDR; no security group to evaluate")
    if src.nlb_no_sg:
        return _pass("sg_egress", f"{src.label} is an NLB without security groups; egress open")
    return _side_check(
        idx, "sg_egress", src.sg_ids, dst, query,
        direction="egress", edges_for=lambda sg: idx.out(sg, R.ALLOWS),
        peer_of=lambda e: e.target, perm_key="IpPermissionsEgress",
        denied_blocker="sg_egress_denied", label=src.label, peer_label=dst.label,
    )


def sg_ingress_check(
    idx: GraphIndex, src: NetworkPoint, dst: NetworkPoint, query: ReachabilityQuery
) -> CheckResult:
    if dst.is_cidr:
        return _skip("sg_ingress", "destination is a CIDR; no security group to evaluate")
    if dst.nlb_no_sg:
        return _pass("sg_ingress", f"{dst.label} is an NLB without security groups; ingress open")
    return _side_check(
        idx, "sg_ingress", dst.sg_ids, src, query,
        direction="ingress", edges_for=lambda sg: idx.inn(sg, R.ALLOWS),
        peer_of=lambda e: e.source, perm_key="IpPermissions",
        denied_blocker="sg_ingress_denied", label=dst.label, peer_label=src.label,
    )


def _side_check(
    idx: GraphIndex,
    check: str,
    own_sgs: list[str],
    other: NetworkPoint,
    query: ReachabilityQuery,
    *,
    direction: str,
    edges_for: Any,
    peer_of: Any,
    perm_key: str,
    denied_blocker: str,
    label: str,
    peer_label: str,
) -> CheckResult:
    if not own_sgs:
        return CheckResult(
            check=check, status="fail",
            detail=f"{label} has no security groups; {direction} traffic cannot be permitted",
            evidence={"blocker": denied_blocker, "protocol": query.protocol, "port": query.port},
        )

    other_sgs = set(other.sg_ids)
    other_nets = [n for a in other.addresses if (n := parse_network(a)) is not None]
    peer_misses: list[str] = []

    for sg in own_sgs:
        for edge in edges_for(sg):
            props = edge.props
            if props.get("direction") != direction:
                continue
            peer = peer_of(edge)
            peer_hit = _peer_matches(peer, other_sgs, other_nets)
            if not peer_hit:
                continue
            if _rule_matches(props, query.protocol, query.port):
                return CheckResult(
                    check=check, status="pass",
                    detail=(
                        f"{_sg_name(idx, sg)} allows {direction} "
                        f"{_proto_port(query)} {'to' if direction == 'egress' else 'from'} "
                        f"{_peer_name(idx, peer)}"
                    ),
                    evidence={"sg_id": sg, "peer": peer, "rule": _rule_summary(props)},
                )
            # right peer, wrong port → closest-miss candidate
            peer_misses.append(
                f"{_sg_name(idx, sg)} allows {_rule_summary(props)} "
                f"{'to' if direction == 'egress' else 'from'} {_peer_name(idx, peer)}"
            )

    # nothing concrete matched — is a prefix-list rule the only thing that could?
    if _prefix_list_would_match(idx, own_sgs, perm_key, query):
        return CheckResult(
            check=check, status="unknown",
            detail=(
                f"the only {direction} rule on {label} that could match "
                f"{_proto_port(query)} references a managed prefix list, "
                f"whose contents are not collected"
            ),
            evidence={"reason": UnknownReason.PREFIX_LIST_RULE_SKIPPED.value},
        )

    detail = f"no {direction} rule on {label}'s security groups permits {_proto_port(query)} "
    detail += f"{'to' if direction == 'egress' else 'from'} {peer_label}"
    if peer_misses:
        detail += f" (closest: {peer_misses[0]})"
    return CheckResult(
        check=check, status="fail", detail=detail,
        evidence={
            "blocker": denied_blocker,
            "own_sgs": own_sgs,
            "peer_sgs": sorted(other_sgs),
            "protocol": query.protocol,
            "port": query.port,
            "closest_miss": peer_misses[0] if peer_misses else None,
        },
    )


# ---------------------------------------------------------------------------


def _peer_matches(peer: str, other_sgs: set[str], other_nets: list[Any]) -> bool:
    if peer in other_sgs:
        return True
    if peer.startswith("cidr:"):
        rule_cidr = peer.removeprefix("cidr:")
        return any(cidr_contains(rule_cidr, net) for net in other_nets)
    return False


def _norm_proto(raw: Any) -> str:
    text = str(raw).lower()
    if text in ("-1", "all"):
        return "all"
    return _PROTO_NUM.get(text, text)


def _rule_matches(props: dict[str, Any], protocol: str, port: int | None) -> bool:
    return _matches(
        _norm_proto(props.get("protocol")), props.get("from_port"), props.get("to_port"),
        protocol, port,
    )


def _perm_matches(perm: dict[str, Any], protocol: str, port: int | None) -> bool:
    return _matches(
        _norm_proto(perm.get("IpProtocol")), perm.get("FromPort"), perm.get("ToPort"),
        protocol, port,
    )


def _matches(
    rule_proto: str, from_port: Any, to_port: Any, protocol: str, port: int | None
) -> bool:
    if rule_proto not in ("all", protocol):
        return False
    if protocol == "icmp" or rule_proto == "all":
        return True
    if port is None:
        return False
    lo = from_port if isinstance(from_port, int) else 0
    hi = to_port if isinstance(to_port, int) else 65535
    return lo <= port <= hi


def _prefix_list_would_match(
    idx: GraphIndex, own_sgs: list[str], perm_key: str, query: ReachabilityQuery
) -> bool:
    for sg in own_sgs:
        for perm in idx.properties(sg).get(perm_key, []) or []:
            if not (perm or {}).get("PrefixListIds"):
                continue
            if _perm_matches(perm, query.protocol, query.port):
                return True
    return False


def _rule_summary(props: dict[str, Any]) -> str:
    proto = _norm_proto(props.get("protocol"))
    if proto == "all":
        return "all traffic"
    fp, tp = props.get("from_port"), props.get("to_port")
    if fp is None and tp is None:
        return f"{proto} all ports"
    if fp == tp:
        return f"{proto} {fp}"
    return f"{proto} {fp}-{tp}"


def _proto_port(query: ReachabilityQuery) -> str:
    if query.protocol == "icmp" or query.port is None:
        return query.protocol
    return f"{query.protocol} {query.port}"


def _sg_name(idx: GraphIndex, sg_id: str) -> str:
    return idx.name(sg_id)


def _peer_name(idx: GraphIndex, peer: str) -> str:
    if peer.startswith("cidr:"):
        return peer.removeprefix("cidr:")
    return idx.name(peer)


def _skip(check: str, detail: str) -> CheckResult:
    return CheckResult(check=check, status="skipped", detail=detail)


def _pass(check: str, detail: str) -> CheckResult:
    return CheckResult(check=check, status="pass", detail=detail)
