"""Exposure computation (spec Section 3).

A resource is exposed when ALL three hold: (a) a security group on it allows
ingress from 0.0.0.0/0 (or ::/0) on some port, (b) it has a public IP / is an
internet-facing load balancer, and (c) its subnet routes to an internet
gateway. Any one missing means the world can't actually reach it — reporting it
would be a false alarm, which the honesty rule forbids.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from atlas.analysis.graphindex import GraphIndex
from atlas.analysis.models import ExposedResource, ExposureReport, OpenPort
from atlas.core.schema import RelationType as R

WORLD_CIDRS = {"0.0.0.0/0", "::/0"}
ADMIN_PORTS = {22, 3389, 5432, 3306, 6379, 27017}
SERVICE_PORTS = {80, 443}
REPORTABLE = {"instance", "load-balancer", "db-instance"}


def compute_exposure(
    graph: Any, collection_id: str, *, computed_at: datetime
) -> ExposureReport:
    idx = GraphIndex(graph)
    resources: list[ExposedResource] = []
    for node_id in idx.all_nodes():
        if idx.resource_type(node_id) not in REPORTABLE:
            continue
        exposed = _assess(idx, node_id)
        if exposed is not None:
            resources.append(exposed)
    resources.sort(key=lambda r: (_severity_rank(r.severity), r.name))
    return ExposureReport(
        collection_id=collection_id, computed_at=computed_at, resources=resources
    )


def _assess(idx: GraphIndex, node_id: str) -> ExposedResource | None:
    rtype = idx.resource_type(node_id)
    sg_ids = idx.targets(node_id, R.SECURED_BY)

    open_ports = _world_open_ports(idx, sg_ids)
    if not open_ports:  # (a)
        return None

    public_ip = _public_ip(idx, node_id, rtype)
    if public_ip is None and not _is_internet_facing(idx, node_id, rtype):  # (b)
        return None

    subnets = idx.targets(node_id, R.IN_SUBNET)
    if not any(_subnet_routes_to_igw(idx, s) for s in subnets):  # (c)
        return None

    vpc_id = _vpc_of(idx, subnets[0]) if subnets else None
    severity = _severity(open_ports)
    top = open_ports[0]
    path = [
        top.cidr,
        f"{_short(top.sg_id)}:{_ports_label(open_ports)}",
        idx.name(node_id),
    ]
    return ExposedResource(
        node_id=node_id,
        name=idx.name(node_id),
        resource_type=rtype,
        subnet_id=subnets[0] if subnets else None,
        vpc_id=vpc_id,
        public_ip=public_ip,
        open_ports=open_ports,
        sg_rule_ids=[p.rule_ref for p in open_ports],
        path=path,
        severity=severity,
    )


def _world_open_ports(idx: GraphIndex, sg_ids: list[str]) -> list[OpenPort]:
    ports: list[OpenPort] = []
    for sg in sg_ids:
        for edge in idx.inn(sg, R.ALLOWS):
            props = edge.props
            if props.get("direction") != "ingress":
                continue
            cidr = edge.source.removeprefix("cidr:")
            if cidr not in WORLD_CIDRS:
                continue
            proto = str(props.get("protocol"))
            fp, tp = props.get("from_port"), props.get("to_port")
            ports.append(
                OpenPort(
                    protocol="all" if proto in ("-1", "all") else proto,
                    from_port=fp if isinstance(fp, int) else None,
                    to_port=tp if isinstance(tp, int) else None,
                    cidr=cidr,
                    sg_id=sg,
                    rule_ref=f"{_short(sg)}/{proto}/{fp}-{tp}",
                )
            )
    # widest / most-dangerous first
    ports.sort(key=lambda p: (0 if _covers_admin(p) else 1, p.from_port or 0))
    return ports


def _public_ip(idx: GraphIndex, node_id: str, rtype: str) -> str | None:
    props = idx.properties(node_id)
    direct = props.get("PublicIpAddress")
    if direct:
        return str(direct)
    if rtype == "instance":
        for eni in idx.sources(node_id, R.ATTACHED_TO):
            if idx.resource_type(eni) != "eni":
                continue
            ip = _eni_public_ip(idx.properties(eni))
            if ip:
                return ip
    if rtype == "eni":
        return _eni_public_ip(props)
    return None


def _eni_public_ip(props: dict[str, Any]) -> str | None:
    assoc = props.get("Association") or {}
    if assoc.get("PublicIp"):
        return str(assoc["PublicIp"])
    for entry in props.get("PrivateIpAddresses", []) or []:
        ip = ((entry or {}).get("Association") or {}).get("PublicIp")
        if ip:
            return str(ip)
    return None


def _is_internet_facing(idx: GraphIndex, node_id: str, rtype: str) -> bool:
    props = idx.properties(node_id)
    if rtype == "load-balancer":
        return str(props.get("Scheme", "")).lower() == "internet-facing"
    if rtype == "db-instance":
        return bool(props.get("PubliclyAccessible"))
    return False


def _subnet_routes_to_igw(idx: GraphIndex, subnet_id: str) -> bool:
    for assoc in idx.out(subnet_id, R.ASSOCIATED_WITH):
        if idx.resource_type(assoc.target) != "route-table":
            continue
        for route in idx.out(assoc.target, R.ROUTES_TO):
            state = route.props.get("state")
            if idx.resource_type(route.target) == "internet-gateway" and state in (None, "active"):
                return True
    return False


def _vpc_of(idx: GraphIndex, subnet_id: str) -> str | None:
    for src in idx.sources(subnet_id, R.CONTAINS):
        if idx.resource_type(src) == "vpc":
            return src
    return None


def _covers_admin(port: OpenPort) -> bool:
    return any(_covers(port, p) for p in ADMIN_PORTS)


def _covers(port: OpenPort, target: int) -> bool:
    if port.protocol == "all":
        return True
    lo = port.from_port if port.from_port is not None else 0
    hi = port.to_port if port.to_port is not None else 65535
    return lo <= target <= hi


def _severity(ports: list[OpenPort]) -> str:
    if any(_covers_admin(p) for p in ports):
        return "open_admin"
    if any(_covers(p, sp) for p in ports for sp in SERVICE_PORTS):
        return "open_service"
    return "open_other"


def _severity_rank(sev: str) -> int:
    return {"open_admin": 0, "open_service": 1, "open_other": 2}.get(sev, 3)


def _ports_label(ports: list[OpenPort]) -> str:
    labels: list[str] = []
    for p in ports:
        if p.protocol == "all":
            labels.append("all")
        elif p.from_port == p.to_port:
            labels.append(str(p.from_port))
        else:
            labels.append(f"{p.from_port}-{p.to_port}")
    return ",".join(dict.fromkeys(labels))


def _short(node_id: str) -> str:
    return node_id.rsplit("/", 1)[-1]
