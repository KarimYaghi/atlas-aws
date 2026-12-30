"""Fix derivation (spec 2.3).

One fix per blocker where a *safe* fix is derivable — SG rule adds, NACL allow
entries, missing routes. Each fix is a copy-ready aws-cli command. ATLAS never
runs them (spec P1): the string is the deliverable. Fixes prefer SG-to-SG
references over CIDRs, NACL entries take the lowest free rule number below the
blocker, and route fixes name the exact route table and CIDR.
"""

from __future__ import annotations

from typing import Any

from atlas.analysis.graphindex import GraphIndex
from atlas.analysis.models import CheckResult, Fix, NetworkPoint, ReachabilityQuery
from atlas.analysis.resolve import vpc_cidrs
from atlas.core.schema import RelationType as R

_PROTO_NUM = {"tcp": "6", "udp": "17", "icmp": "1", "all": "-1"}


def build_fixes(
    idx: GraphIndex,
    src: NetworkPoint,
    dst: NetworkPoint,
    blockers: list[CheckResult],
    query: ReachabilityQuery,
) -> list[Fix]:
    fixes: list[Fix] = []
    for blocker in blockers:
        fix = _fix_for(idx, src, dst, blocker, query)
        if fix is not None:
            fixes.append(fix)
    return fixes


def _fix_for(
    idx: GraphIndex,
    src: NetworkPoint,
    dst: NetworkPoint,
    blocker: CheckResult,
    query: ReachabilityQuery,
) -> Fix | None:
    code = blocker.evidence.get("blocker")
    if code == "sg_ingress_denied":
        return _sg_ingress_fix(idx, src, dst, query)
    if code == "sg_egress_denied":
        return _sg_egress_fix(idx, src, dst, query)
    if code == "nacl_denied":
        return _nacl_fix(idx, blocker, query)
    if code in ("no_route", "route_blackhole"):
        return _route_fix(idx, src, dst, blocker)
    return None


# -- security groups ----------------------------------------------------------


def _sg_ingress_fix(
    idx: GraphIndex, src: NetworkPoint, dst: NetworkPoint, query: ReachabilityQuery
) -> Fix | None:
    if not dst.sg_ids:
        return None
    group = _short(dst.sg_ids[0])
    port_args, port_text = _sg_port_args(query)
    if src.sg_ids:  # prefer SG-to-SG (spec 2.3)
        peer = _short(src.sg_ids[0])
        peer_flag = f"--source-group {peer}"
        peer_text = peer
        risk = f"Also lets every member of {peer} reach {port_text} on {group}."
    else:
        cidr = src.addresses[0] if src.addresses else "0.0.0.0/0"
        peer_flag = f"--cidr {cidr}"
        peer_text = cidr
        risk = f"Opens {port_text} on {group} to the whole CIDR {cidr}."
    return Fix(
        summary=f"Add ingress rule to {group} allowing {port_text} from {peer_text}",
        cli=(
            f"aws ec2 authorize-security-group-ingress --group-id {group} "
            f"--protocol {query.protocol} {port_args} {peer_flag}"
        ),
        risk_note=risk,
    )


def _sg_egress_fix(
    idx: GraphIndex, src: NetworkPoint, dst: NetworkPoint, query: ReachabilityQuery
) -> Fix | None:
    if not src.sg_ids:
        return None
    group = _short(src.sg_ids[0])
    port_args, port_text = _sg_port_args(query)
    if dst.sg_ids:
        peer = _short(dst.sg_ids[0])
        peer_flag = f"--source-group {peer}"
        peer_text = peer
        risk = f"Lets all of {group} initiate {port_text} to {peer}."
    else:
        cidr = dst.addresses[0] if dst.addresses else "0.0.0.0/0"
        peer_flag = f"--cidr {cidr}"
        peer_text = cidr
        risk = None
    return Fix(
        summary=f"Add egress rule to {group} allowing {port_text} to {peer_text}",
        cli=(
            f"aws ec2 authorize-security-group-egress --group-id {group} "
            f"--protocol {query.protocol} {port_args} {peer_flag}"
        ),
        risk_note=risk,
    )


def _sg_port_args(query: ReachabilityQuery) -> tuple[str, str]:
    if query.protocol == "icmp" or query.port is None:
        return "--port -1", query.protocol
    return f"--port {query.port}", f"{query.protocol.upper()} {query.port}"


# -- NACLs --------------------------------------------------------------------


def _nacl_fix(idx: GraphIndex, blocker: CheckResult, query: ReachabilityQuery) -> Fix | None:
    ev = blocker.evidence
    nacl_id = ev.get("nacl_id")
    if not nacl_id:
        return None
    egress = bool(ev.get("egress"))
    lo = ev.get("port_low")
    hi = ev.get("port_high")
    cidr = ev.get("peer_cidr") or "0.0.0.0/0"
    blocking = ev.get("rule_number")
    rule_no = _free_rule_number(idx, nacl_id, egress, below=blocking)
    proto_num = _PROTO_NUM.get(query.protocol, query.protocol)
    direction = "--egress" if egress else "--ingress"
    acl = _short(nacl_id)

    parts = [
        f"aws ec2 create-network-acl-entry --network-acl-id {acl}",
        f"--rule-number {rule_no} --protocol {proto_num}",
    ]
    if query.protocol != "icmp" and (lo is not None or hi is not None):
        parts.append(f"--port-range From={lo or 0},To={hi if hi is not None else 65535}")
    parts.append(f"--cidr-block {cidr} --rule-action allow {direction}")
    leg = ev.get("leg", "traffic")
    return Fix(
        summary=f"Add allow rule {rule_no} to {acl} for the {leg} leg",
        cli=" ".join(parts),
        risk_note="NACL rules apply to the entire subnet, not just this resource.",
    )


def _free_rule_number(
    idx: GraphIndex, nacl_id: str, egress: bool, *, below: Any
) -> int:
    used = {
        n
        for e in idx.properties(nacl_id).get("Entries", []) or []
        if bool(e.get("Egress")) == egress and isinstance(n := e.get("RuleNumber"), int)
    }
    ceiling = below - 1 if isinstance(below, int) else 32766
    for candidate in range(min(ceiling, 32766), 0, -1):
        if candidate not in used:
            return candidate
    return 1


# -- routes -------------------------------------------------------------------


def _route_fix(
    idx: GraphIndex, src: NetworkPoint, dst: NetworkPoint, blocker: CheckResult
) -> Fix | None:
    rtb = blocker.evidence.get("route_table")
    if not rtb:
        return None
    # route_forward is the source's table needing a route to the dest VPC, and
    # vice-versa for route_return.
    to_point = dst if blocker.check == "route_forward" else src
    frm_point = src if blocker.check == "route_forward" else dst
    if not to_point.vpc_id or not frm_point.vpc_id:
        return None
    peering = _peering_between(idx, frm_point.vpc_id, to_point.vpc_id)
    if peering is None:
        return None  # only peering routes are safely derivable in v1
    dest_cidr = (vpc_cidrs(idx, to_point.vpc_id) or ["0.0.0.0/0"])[0]
    blackholed = blocker.evidence.get("blocker") == "route_blackhole"
    verb = "replace-route" if blackholed else "create-route"
    rtb_short = _short(rtb)
    return Fix(
        summary=f"Add route in {rtb_short} for {dest_cidr} via peering {peering}",
        cli=(
            f"aws ec2 {verb} --route-table-id {rtb_short} "
            f"--destination-cidr-block {dest_cidr} --vpc-peering-connection-id {peering}"
        ),
        risk_note=None,
    )


def _peering_between(idx: GraphIndex, vpc_a: str, vpc_b: str) -> str | None:
    for edge in idx.out(vpc_a, R.PEERED_WITH):
        if edge.target == vpc_b:
            pid = edge.props.get("peering_id")
            return str(pid) if pid else None
    return None


def _short(node_id: str) -> str:
    return node_id.rsplit("/", 1)[-1]
