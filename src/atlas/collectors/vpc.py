"""VPC collector.

APIs called:  DescribeVpcs, DescribeSubnets, DescribeRouteTables,
              DescribeInternetGateways, DescribeVpnGateways, DescribeNatGateways,
              DescribeVpcPeeringConnections, DescribeVpcEndpoints,
              DescribeNetworkAcls, DescribeTransitGatewayAttachments
Nodes:        vpc, subnet, route-table, internet-gateway, vpn-gateway,
              nat-gateway, vpc-peering, vpc-endpoint, network-acl,
              tgw-attachment, aws-service (synthetic, for endpoints)
Edges:        vpc→CONTAINS subnet; igw/vgw→ATTACHED_TO vpc; nat→IN_SUBNET;
              subnet→ASSOCIATED_WITH route-table {association_type explicit|main};
              route-table→ROUTES_TO igw|nat|peering|tgw|eni {destination_cidr, state};
              subnet→ASSOCIATED_WITH network-acl; vpcA→PEERED_WITH vpcB (both
              directions) {peering_id, status}; endpoint→ENDPOINT_FOR aws-service
              {endpoint_type}; endpoint→IN_SUBNET (interface type);
              tgw-attachment→ATTACHED_TO vpc
"""

from typing import Any

import boto3

from atlas.aws.sessions import client_for
from atlas.collectors.base import (
    CollectionContext,
    CollectionResult,
    Collector,
    ResourceFactory,
    register_collector,
)
from atlas.core.schema import (
    RelationType,
    arn_for_eni,
    arn_for_internet_gateway,
    arn_for_nat_gateway,
    arn_for_network_acl,
    arn_for_route_table,
    arn_for_subnet,
    arn_for_tgw_attachment,
    arn_for_vpc,
    arn_for_vpc_endpoint,
    arn_for_vpc_peering,
    ec2_arn,
    json_safe,
    make_awsservice_node,
    name_from,
    normalize_tags,
)


@register_collector
class VpcCollector(Collector):
    service = "vpc"
    regional = True

    def collect(
        self, session: boto3.Session, account_id: str, region: str, ctx: CollectionContext
    ) -> CollectionResult:
        ec2 = client_for(session, "ec2")
        f = ResourceFactory("vpc", account_id, region, ctx)
        result = CollectionResult()

        def simple_nodes(
            paginator_name: str,
            list_key: str,
            id_key: str,
            resource_type: str,
            arn_builder: Any,
            state_key: str | None = "State",
            tags_key: str = "Tags",
        ) -> list[dict[str, Any]]:
            items = []
            for page in ec2.get_paginator(paginator_name).paginate():
                items.extend(page[list_key])
            for item in items:
                node_id = arn_builder(region, account_id, item[id_key])
                tags = normalize_tags(item.get(tags_key))
                state = (item.get(state_key) or "").lower() if state_key else ""
                result.nodes.append(
                    f.node(
                        node_id,
                        resource_type,
                        name_from(tags, item[id_key]),
                        arn=node_id,
                        state=state,
                        tags=tags,
                        properties=json_safe(item),
                    )
                )
            return items

        # --- VPCs and subnets ---
        vpcs = simple_nodes("describe_vpcs", "Vpcs", "VpcId", "vpc", arn_for_vpc)
        subnets = simple_nodes("describe_subnets", "Subnets", "SubnetId", "subnet", arn_for_subnet)
        for subnet in subnets:
            result.edges.append(
                f.edge(
                    arn_for_vpc(region, account_id, subnet["VpcId"]),
                    RelationType.CONTAINS,
                    arn_for_subnet(region, account_id, subnet["SubnetId"]),
                )
            )

        # --- route tables: associations + routes ---
        route_tables = []
        for page in ec2.get_paginator("describe_route_tables").paginate():
            route_tables.extend(page["RouteTables"])

        main_rtb_by_vpc: dict[str, str] = {}
        explicitly_associated_subnets: set[str] = set()
        for rtb in route_tables:
            rtb_arn = arn_for_route_table(region, account_id, rtb["RouteTableId"])
            tags = normalize_tags(rtb.get("Tags"))
            result.nodes.append(
                f.node(
                    rtb_arn,
                    "route-table",
                    name_from(tags, rtb["RouteTableId"]),
                    arn=rtb_arn,
                    tags=tags,
                    properties=json_safe(rtb),
                )
            )
            for assoc in rtb.get("Associations", []):
                if assoc.get("Main"):
                    main_rtb_by_vpc[rtb["VpcId"]] = rtb_arn
                elif assoc.get("SubnetId"):
                    explicitly_associated_subnets.add(assoc["SubnetId"])
                    result.edges.append(
                        f.edge(
                            arn_for_subnet(region, account_id, assoc["SubnetId"]),
                            RelationType.ASSOCIATED_WITH,
                            rtb_arn,
                            {"association_type": "explicit"},
                        )
                    )
            for route in rtb.get("Routes", []):
                target = _route_target(route, region, account_id)
                if target is None:
                    continue
                destination = (
                    route.get("DestinationCidrBlock")
                    or route.get("DestinationIpv6CidrBlock")
                    or route.get("DestinationPrefixListId")
                    or ""
                )
                result.edges.append(
                    f.edge(
                        rtb_arn,
                        RelationType.ROUTES_TO,
                        target,
                        {"destination_cidr": destination, "state": route.get("State")},
                        qualifier=destination,
                    )
                )

        # main-table fallback: subnets with no explicit association (spec 5.3)
        for subnet in subnets:
            if subnet["SubnetId"] in explicitly_associated_subnets:
                continue
            main_rtb = main_rtb_by_vpc.get(subnet["VpcId"])
            if main_rtb:
                result.edges.append(
                    f.edge(
                        arn_for_subnet(region, account_id, subnet["SubnetId"]),
                        RelationType.ASSOCIATED_WITH,
                        main_rtb,
                        {"association_type": "main"},
                    )
                )

        # --- internet gateways / VPN gateways ---
        igws = simple_nodes(
            "describe_internet_gateways",
            "InternetGateways",
            "InternetGatewayId",
            "internet-gateway",
            arn_for_internet_gateway,
            state_key=None,
        )
        for igw in igws:
            for att in igw.get("Attachments", []):
                if att.get("VpcId"):
                    result.edges.append(
                        f.edge(
                            arn_for_internet_gateway(region, account_id, igw["InternetGatewayId"]),
                            RelationType.ATTACHED_TO,
                            arn_for_vpc(region, account_id, att["VpcId"]),
                        )
                    )
        for vgw in ec2.describe_vpn_gateways().get("VpnGateways", []):
            vgw_arn = ec2_arn(region, account_id, "vpn-gateway", vgw["VpnGatewayId"])
            tags = normalize_tags(vgw.get("Tags"))
            result.nodes.append(
                f.node(
                    vgw_arn,
                    "vpn-gateway",
                    name_from(tags, vgw["VpnGatewayId"]),
                    arn=vgw_arn,
                    state=(vgw.get("State") or "").lower(),
                    tags=tags,
                    properties=json_safe(vgw),
                )
            )
            for att in vgw.get("VpcAttachments", []):
                if att.get("VpcId"):
                    result.edges.append(
                        f.edge(
                            vgw_arn,
                            RelationType.ATTACHED_TO,
                            arn_for_vpc(region, account_id, att["VpcId"]),
                        )
                    )

        # --- NAT gateways ---
        nats = simple_nodes(
            "describe_nat_gateways", "NatGateways", "NatGatewayId", "nat-gateway",
            arn_for_nat_gateway,
        )
        for nat in nats:
            if nat.get("SubnetId"):
                result.edges.append(
                    f.edge(
                        arn_for_nat_gateway(region, account_id, nat["NatGatewayId"]),
                        RelationType.IN_SUBNET,
                        arn_for_subnet(region, account_id, nat["SubnetId"]),
                    )
                )

        # --- network ACLs ---
        nacls = []
        for page in ec2.get_paginator("describe_network_acls").paginate():
            nacls.extend(page["NetworkAcls"])
        for nacl in nacls:
            nacl_arn = arn_for_network_acl(region, account_id, nacl["NetworkAclId"])
            tags = normalize_tags(nacl.get("Tags"))
            result.nodes.append(
                f.node(
                    nacl_arn,
                    "network-acl",
                    name_from(tags, nacl["NetworkAclId"]),
                    arn=nacl_arn,
                    tags=tags,
                    properties=json_safe(nacl),
                )
            )
            for assoc in nacl.get("Associations", []):
                if assoc.get("SubnetId"):
                    result.edges.append(
                        f.edge(
                            arn_for_subnet(region, account_id, assoc["SubnetId"]),
                            RelationType.ASSOCIATED_WITH,
                            nacl_arn,
                            {"association_type": "explicit"},
                        )
                    )

        # --- VPC peering: 2 edges, one per direction (spec 5.3) ---
        peerings = []
        for page in ec2.get_paginator("describe_vpc_peering_connections").paginate():
            peerings.extend(page["VpcPeeringConnections"])
        for pcx in peerings:
            pcx_id = pcx["VpcPeeringConnectionId"]
            pcx_arn = arn_for_vpc_peering(region, account_id, pcx_id)
            tags = normalize_tags(pcx.get("Tags"))
            status = (pcx.get("Status") or {}).get("Code", "")
            result.nodes.append(
                f.node(
                    pcx_arn,
                    "vpc-peering",
                    name_from(tags, pcx_id),
                    arn=pcx_arn,
                    state=status.lower(),
                    tags=tags,
                    properties=json_safe(pcx),
                )
            )
            requester = pcx.get("RequesterVpcInfo", {})
            accepter = pcx.get("AccepterVpcInfo", {})
            if requester.get("VpcId") and accepter.get("VpcId"):
                req_arn = arn_for_vpc(
                    requester.get("Region", region), requester.get("OwnerId", account_id),
                    requester["VpcId"],
                )
                acc_arn = arn_for_vpc(
                    accepter.get("Region", region), accepter.get("OwnerId", account_id),
                    accepter["VpcId"],
                )
                props = {"peering_id": pcx_id, "status": status}
                result.edges.append(
                    f.edge(req_arn, RelationType.PEERED_WITH, acc_arn, dict(props))
                )
                result.edges.append(
                    f.edge(acc_arn, RelationType.PEERED_WITH, req_arn, dict(props))
                )

        # --- VPC endpoints ---
        endpoints = []
        for page in ec2.get_paginator("describe_vpc_endpoints").paginate():
            endpoints.extend(page["VpcEndpoints"])
        for vpce in endpoints:
            vpce_arn = arn_for_vpc_endpoint(region, account_id, vpce["VpcEndpointId"])
            tags = normalize_tags(vpce.get("Tags"))
            result.nodes.append(
                f.node(
                    vpce_arn,
                    "vpc-endpoint",
                    name_from(tags, vpce["VpcEndpointId"]),
                    arn=vpce_arn,
                    state=(vpce.get("State") or "").lower(),
                    tags=tags,
                    properties=json_safe(vpce),
                )
            )
            service_name = vpce.get("ServiceName")
            if service_name:
                service_node = make_awsservice_node(
                    service_name, account_id, ctx.collected_at, ctx.run_id
                )
                result.nodes.append(service_node)
                result.edges.append(
                    f.edge(
                        vpce_arn,
                        RelationType.ENDPOINT_FOR,
                        service_node.id,
                        {"endpoint_type": vpce.get("VpcEndpointType")},
                    )
                )
            if (vpce.get("VpcEndpointType") or "").lower() == "interface":
                for subnet_id in vpce.get("SubnetIds", []):
                    result.edges.append(
                        f.edge(
                            vpce_arn,
                            RelationType.IN_SUBNET,
                            arn_for_subnet(region, account_id, subnet_id),
                        )
                    )

        # --- transit gateway attachments ---
        tgw_attachments = []
        for page in ec2.get_paginator("describe_transit_gateway_attachments").paginate():
            tgw_attachments.extend(page["TransitGatewayAttachments"])
        for att in tgw_attachments:
            att_arn = arn_for_tgw_attachment(region, account_id, att["TransitGatewayAttachmentId"])
            tags = normalize_tags(att.get("Tags"))
            result.nodes.append(
                f.node(
                    att_arn,
                    "tgw-attachment",
                    name_from(tags, att["TransitGatewayAttachmentId"]),
                    arn=att_arn,
                    state=(att.get("State") or "").lower(),
                    tags=tags,
                    properties=json_safe(att),
                )
            )
            if att.get("ResourceType") == "vpc" and att.get("ResourceId"):
                result.edges.append(
                    f.edge(
                        att_arn,
                        RelationType.ATTACHED_TO,
                        arn_for_vpc(region, account_id, att["ResourceId"]),
                    )
                )

        _ = vpcs  # nodes already emitted; VPC properties carried on each node
        return result


def _route_target(route: dict[str, Any], region: str, account_id: str) -> str | None:
    """Map one route to its target node id — igw|nat|peering|tgw|eni (spec 7.3).

    `local` routes and blackholes without a resolvable target return None.
    """
    gateway_id = route.get("GatewayId") or ""
    if route.get("NatGatewayId"):
        return arn_for_nat_gateway(region, account_id, route["NatGatewayId"])
    if route.get("VpcPeeringConnectionId"):
        return arn_for_vpc_peering(region, account_id, route["VpcPeeringConnectionId"])
    if route.get("TransitGatewayId"):
        return ec2_arn(region, account_id, "transit-gateway", route["TransitGatewayId"])
    if route.get("NetworkInterfaceId"):
        return arn_for_eni(region, account_id, route["NetworkInterfaceId"])
    if gateway_id.startswith("igw-"):
        return arn_for_internet_gateway(region, account_id, gateway_id)
    if gateway_id.startswith("vgw-"):
        return ec2_arn(region, account_id, "vpn-gateway", gateway_id)
    if gateway_id.startswith("vpce-"):
        return arn_for_vpc_endpoint(region, account_id, gateway_id)
    return None
