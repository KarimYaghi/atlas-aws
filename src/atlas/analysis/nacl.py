"""Network ACL evaluation (spec 3.2.2 step 4).

NACLs are stateless, so a connection needs FOUR legs to pass: the forward
request out of the source subnet and into the destination subnet, AND the
return response out of the destination subnet and back into the source subnet
on ephemeral ports. The return legs are the classic gotcha — forward allowed,
ephemeral return denied. Rules evaluate in rule-number order, first match wins,
with an implicit final deny.

Same subnet for both endpoints → traffic never crosses a subnet boundary, so
NACLs don't apply and we skip with a trace note.
"""

from __future__ import annotations

from ipaddress import IPv4Network
from typing import Any

from atlas.analysis.graphindex import GraphIndex
from atlas.analysis.ipam import cidr_contains, parse_network
from atlas.analysis.models import CheckResult, NetworkPoint, ReachabilityQuery, UnknownReason
from atlas.core.schema import RelationType as R

EPHEMERAL_LO, EPHEMERAL_HI = 1024, 65535
_PROTO_NUM = {"6": "tcp", "17": "udp", "1": "icmp", "58": "icmp"}


def nacl_checks(
    idx: GraphIndex, src: NetworkPoint, dst: NetworkPoint, query: ReachabilityQuery
) -> list[CheckResult]:
    if src.is_cidr or dst.is_cidr:
        return [_skip("nacl", "a CIDR endpoint has no subnet NACL to evaluate")]
    if not src.subnet_id or not dst.subnet_id:
        return [_skip("nacl", "subnet unknown for an endpoint; NACLs not evaluated")]
    if src.subnet_id == dst.subnet_id:
        return [
            _skip("nacl", "both endpoints are in the same subnet; NACLs do not apply")
        ]

    src_net = _net(src)
    dst_net = _net(dst)
    if src_net is None or dst_net is None:
        return [
            CheckResult(
                check="nacl", status="unknown",
                detail="no IP known for an endpoint; NACL legs cannot be matched",
                evidence={"reason": UnknownReason.NO_IP_KNOWN.value},
            )
        ]

    src_nacl = _nacl_for(idx, src.subnet_id)
    dst_nacl = _nacl_for(idx, dst.subnet_id)
    legs: list[CheckResult] = []
    proto, port = query.protocol, query.port

    # (a) forward request leaving the source subnet, to the dest IP:port
    legs.append(_leg(idx, "nacl_out", src_nacl, egress=True, peer=dst_net,
                     protocol=proto, lo=port, hi=port, direction="outbound to"))
    # (b) forward request entering the dest subnet, from the source IP:port
    legs.append(_leg(idx, "nacl_in", dst_nacl, egress=False, peer=src_net,
                     protocol=proto, lo=port, hi=port, direction="inbound from"))
    # (c) return response leaving the dest subnet, to the source ephemeral port
    legs.append(_leg(idx, "nacl_return_out", dst_nacl, egress=True, peer=src_net,
                     protocol=proto, lo=EPHEMERAL_LO, hi=EPHEMERAL_HI,
                     direction="return outbound to", ephemeral=True))
    # (d) return response entering the source subnet, on ephemeral ports
    legs.append(_leg(idx, "nacl_return_in", src_nacl, egress=False, peer=dst_net,
                     protocol=proto, lo=EPHEMERAL_LO, hi=EPHEMERAL_HI,
                     direction="return inbound from", ephemeral=True))
    return legs


def _leg(
    idx: GraphIndex,
    check: str,
    nacl_id: str | None,
    *,
    egress: bool,
    peer: IPv4Network,
    protocol: str,
    lo: int | None,
    hi: int | None,
    direction: str,
    ephemeral: bool = False,
) -> CheckResult:
    if nacl_id is None:
        return _skip(check, "no NACL associated with the subnet in collected data")
    entries = [e for e in idx.properties(nacl_id).get("Entries", []) or [] if e]
    applicable = sorted(
        (e for e in entries if bool(e.get("Egress")) == egress),
        key=lambda e: _rule_number(e),
    )
    port_desc = "ephemeral 1024-65535" if ephemeral else _port_desc(protocol, lo)
    for entry in applicable:
        if not _entry_matches(entry, peer, protocol, lo, hi):
            continue
        rule_no = _rule_number(entry)
        action = str(entry.get("RuleAction", "")).lower()
        if action == "allow":
            return CheckResult(
                check=check, status="pass",
                detail=f"{idx.name(nacl_id)} rule {rule_no} allows {direction} "
                f"{peer} ({protocol} {port_desc})",
                evidence={"nacl_id": nacl_id, "rule_number": rule_no, "action": "allow"},
            )
        return CheckResult(
            check=check, status="fail",
            detail=f"{idx.name(nacl_id)} rule {rule_no} DENIES {direction} "
            f"{peer} ({protocol} {port_desc})",
            evidence={
                "blocker": "nacl_denied", "nacl_id": nacl_id, "rule_number": rule_no,
                "egress": egress, "leg": check, "protocol": protocol,
                "port_low": lo, "port_high": hi, "peer_cidr": str(peer),
            },
        )
    # no rule matched → implicit final deny
    return CheckResult(
        check=check, status="fail",
        detail=f"{idx.name(nacl_id)} has no rule permitting {direction} {peer} "
        f"({protocol} {port_desc}); implicit deny applies",
        evidence={
            "blocker": "nacl_denied", "nacl_id": nacl_id, "rule_number": None,
            "egress": egress, "leg": check, "protocol": protocol,
            "port_low": lo, "port_high": hi, "peer_cidr": str(peer),
        },
    )


def _entry_matches(
    entry: dict[str, Any], peer: IPv4Network, protocol: str, lo: int | None, hi: int | None
) -> bool:
    proto = _norm_proto(entry.get("Protocol"))
    if proto not in ("all", protocol):
        return False
    if not cidr_contains(str(entry.get("CidrBlock", "")), peer):
        return False
    if proto == "all" or protocol == "icmp":
        return True
    pr = entry.get("PortRange") or {}
    rf, rt = pr.get("From"), pr.get("To")
    if rf is None and rt is None:
        return True  # tcp/udp rule with no explicit range → all ports
    rule_lo = rf if isinstance(rf, int) else 0
    rule_hi = rt if isinstance(rt, int) else 65535
    req_lo = lo if lo is not None else 0
    req_hi = hi if hi is not None else 65535
    return rule_lo <= req_hi and rule_hi >= req_lo  # ranges overlap


def _nacl_for(idx: GraphIndex, subnet_id: str) -> str | None:
    for edge in idx.out(subnet_id, R.ASSOCIATED_WITH):
        if idx.resource_type(edge.target) == "network-acl":
            return edge.target
    return None


def _net(point: NetworkPoint) -> IPv4Network | None:
    for addr in point.addresses:
        net = parse_network(addr)
        if net is not None:
            return net
    return None


def _rule_number(entry: dict[str, Any]) -> int:
    n = entry.get("RuleNumber")
    return n if isinstance(n, int) else 32767


def _norm_proto(raw: Any) -> str:
    text = str(raw).lower()
    if text in ("-1", "all"):
        return "all"
    return _PROTO_NUM.get(text, text)


def _port_desc(protocol: str, port: int | None) -> str:
    if protocol == "icmp" or port is None:
        return "all"
    return str(port)


def _skip(check: str, detail: str) -> CheckResult:
    return CheckResult(check=check, status="skipped", detail=detail)
