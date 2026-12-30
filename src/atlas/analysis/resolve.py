"""Resolve a query endpoint id → concrete NetworkPoints (spec 3.2.1).

Instance → its ENIs (primary first). RDS / Lambda / LB → one point per subnet
(IP treated as "any IP in that subnet" where the address isn't known). Direct
ENI and `cidr:*` nodes are valid endpoints too. A non-VPC lambda, or anything
we can't place on the network, is a hard UNKNOWN — never a guess.
"""

from __future__ import annotations

from typing import Any

from atlas.analysis.graphindex import GraphIndex
from atlas.analysis.models import (
    EndpointResolution,
    NetworkPoint,
    NodeRef,
    UnknownReason,
)
from atlas.core.schema import RelationType as R


def subnet_vpc(idx: GraphIndex, subnet_id: str) -> str | None:
    for src in idx.sources(subnet_id, R.CONTAINS):
        if idx.resource_type(src) == "vpc":
            return src
    # fall back to the subnet's own recorded VpcId if the CONTAINS edge is absent
    vpc_id = idx.properties(subnet_id).get("VpcId")
    return str(vpc_id) if vpc_id else None


def subnet_cidr(idx: GraphIndex, subnet_id: str) -> str | None:
    cidr = idx.properties(subnet_id).get("CidrBlock")
    return str(cidr) if cidr else None


def vpc_cidrs(idx: GraphIndex, vpc_id: str) -> list[str]:
    props = idx.properties(vpc_id)
    cidrs: list[str] = []
    primary = props.get("CidrBlock")
    if primary:
        cidrs.append(str(primary))
    for assoc in props.get("CidrBlockAssociationSet", []) or []:
        block = (assoc or {}).get("CidrBlock")
        state = ((assoc or {}).get("CidrBlockState") or {}).get("State")
        if block and str(block) not in cidrs and state in (None, "associated"):
            cidrs.append(str(block))
    return cidrs


def _sg_ids(idx: GraphIndex, node_id: str) -> list[str]:
    return idx.targets(node_id, R.SECURED_BY)


def _eni_addresses(props: dict[str, Any]) -> list[str]:
    addrs: list[str] = []
    for entry in props.get("PrivateIpAddresses", []) or []:
        ip = (entry or {}).get("PrivateIpAddress")
        if ip:
            addrs.append(f"{ip}/32")
    if not addrs and props.get("PrivateIpAddress"):
        addrs.append(f"{props['PrivateIpAddress']}/32")
    return addrs


def _point_for_eni(idx: GraphIndex, eni_id: str) -> NetworkPoint:
    props = idx.properties(eni_id)
    attrs = idx.attrs(eni_id)
    subnets = idx.targets(eni_id, R.IN_SUBNET)
    subnet_id = subnets[0] if subnets else None
    vpc_id = subnet_vpc(idx, subnet_id) if subnet_id else None
    return NetworkPoint(
        node_id=eni_id,
        label=idx.name(eni_id),
        kind="eni",
        subnet_id=subnet_id,
        vpc_id=vpc_id,
        addresses=_eni_addresses(props),
        ip_known=bool(_eni_addresses(props)),
        sg_ids=_sg_ids(idx, eni_id),
        region=attrs.get("region"),
        account_id=attrs.get("account_id"),
    )


def _instance_enis(idx: GraphIndex, instance_id: str) -> list[str]:
    enis = [
        e.source
        for e in idx.inn(instance_id, R.ATTACHED_TO)
        if idx.resource_type(e.source) == "eni"
    ]
    # primary ENI (device index 0) first
    def device_index(eni_id: str) -> int:
        att = idx.properties(eni_id).get("Attachment") or {}
        idx_val = att.get("DeviceIndex")
        return int(idx_val) if isinstance(idx_val, int) else 99

    return sorted(enis, key=device_index)


def _subnet_points(
    idx: GraphIndex,
    node_id: str,
    *,
    ip_known: bool,
    nlb_no_sg: bool = False,
) -> list[NetworkPoint]:
    """One point per subnet the resource sits in; address = the subnet CIDR."""
    attrs = idx.attrs(node_id)
    sg_ids = _sg_ids(idx, node_id)
    points: list[NetworkPoint] = []
    for subnet_id in idx.targets(node_id, R.IN_SUBNET):
        cidr = subnet_cidr(idx, subnet_id)
        points.append(
            NetworkPoint(
                node_id=node_id,
                label=idx.name(node_id),
                kind="resource",
                subnet_id=subnet_id,
                vpc_id=subnet_vpc(idx, subnet_id),
                addresses=[cidr] if cidr else [],
                ip_known=ip_known,
                sg_ids=sg_ids,
                nlb_no_sg=nlb_no_sg,
                region=attrs.get("region"),
                account_id=attrs.get("account_id"),
            )
        )
    return points


def _ref(idx: GraphIndex, node_id: str) -> NodeRef:
    return NodeRef(id=node_id, name=idx.name(node_id), resource_type=idx.resource_type(node_id))


def resolve_endpoint(idx: GraphIndex, node_id: str) -> EndpointResolution:
    # bare CIDR endpoint (used by the exposure overlay / internet source)
    if node_id.startswith("cidr:") or idx.resource_type(node_id) == "cidr":
        cidr = node_id.removeprefix("cidr:")
        ref = NodeRef(id=node_id, name=idx.name(node_id) or cidr, resource_type="cidr")
        return EndpointResolution(
            ref=ref,
            points=[
                NetworkPoint(
                    node_id=node_id,
                    label=ref.name,
                    kind="cidr",
                    addresses=[cidr],
                    is_cidr=True,
                    cidr=cidr,
                )
            ],
        )

    if not idx.has(node_id):
        return EndpointResolution(
            ref=NodeRef(id=node_id),
            unknown_reason=UnknownReason.ENDPOINT_UNRESOLVED,
            unknown_detail=f"node {node_id} is not in the latest collection",
        )

    ref = _ref(idx, node_id)
    rtype = ref.resource_type

    if rtype == "instance":
        enis = _instance_enis(idx, node_id)
        if enis:
            return EndpointResolution(ref=ref, points=[_point_for_eni(idx, e) for e in enis])
        # no collected ENIs: fall back to the instance's own placement
        props = idx.properties(node_id)
        subnets = idx.targets(node_id, R.IN_SUBNET)
        subnet_id = subnets[0] if subnets else None
        addrs = [f"{props['PrivateIpAddress']}/32"] if props.get("PrivateIpAddress") else []
        point = NetworkPoint(
            node_id=node_id,
            label=ref.name,
            kind="resource",
            subnet_id=subnet_id,
            vpc_id=subnet_vpc(idx, subnet_id) if subnet_id else None,
            addresses=addrs,
            ip_known=bool(addrs),
            sg_ids=_sg_ids(idx, node_id),
            region=idx.attrs(node_id).get("region"),
            account_id=idx.attrs(node_id).get("account_id"),
        )
        return EndpointResolution(ref=ref, points=[point])

    if rtype == "eni":
        return EndpointResolution(ref=ref, points=[_point_for_eni(idx, node_id)])

    if rtype == "db-instance":
        return EndpointResolution(
            ref=ref, points=_subnet_points(idx, node_id, ip_known=False)
        )

    if rtype == "function":
        if not idx.targets(node_id, R.IN_SUBNET):
            return EndpointResolution(
                ref=ref,
                unknown_reason=UnknownReason.LAMBDA_NOT_IN_VPC,
                unknown_detail=f"lambda {ref.name} is not attached to a VPC",
            )
        return EndpointResolution(
            ref=ref, points=_subnet_points(idx, node_id, ip_known=False)
        )

    if rtype == "load-balancer":
        props = idx.properties(node_id)
        is_nlb = str(props.get("Type", "")).lower() == "network"
        nlb_no_sg = is_nlb and not _sg_ids(idx, node_id)
        return EndpointResolution(
            ref=ref,
            points=_subnet_points(idx, node_id, ip_known=False, nlb_no_sg=nlb_no_sg),
        )

    # anything else placed in a subnet: best-effort generic resolution
    if idx.targets(node_id, R.IN_SUBNET):
        return EndpointResolution(
            ref=ref, points=_subnet_points(idx, node_id, ip_known=False)
        )

    return EndpointResolution(
        ref=ref,
        unknown_reason=UnknownReason.ENDPOINT_UNRESOLVED,
        unknown_detail=f"{rtype} {ref.name} has no resolvable network placement",
    )
