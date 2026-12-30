import boto3

from atlas.collectors.base import CollectionContext
from atlas.collectors.vpc import VpcCollector
from atlas.core.schema import (
    RelationType,
    arn_for_internet_gateway,
    arn_for_nat_gateway,
    arn_for_network_acl,
    arn_for_route_table,
    arn_for_subnet,
    arn_for_vpc,
    arn_for_vpc_endpoint,
    arn_for_vpc_peering,
    awsservice_node_id,
)
from tests.test_collectors.conftest import ACCOUNT_ID, REGION, assert_edge, nodes_of_type


def test_vpc_collector_nodes_and_edges(aws: boto3.Session, ctx: CollectionContext) -> None:
    ec2 = aws.client("ec2")
    vpc_id = ec2.create_vpc(CidrBlock="10.0.0.0/16")["Vpc"]["VpcId"]
    public = ec2.create_subnet(VpcId=vpc_id, CidrBlock="10.0.1.0/24")["Subnet"]["SubnetId"]
    private = ec2.create_subnet(VpcId=vpc_id, CidrBlock="10.0.2.0/24")["Subnet"]["SubnetId"]

    igw_id = ec2.create_internet_gateway()["InternetGateway"]["InternetGatewayId"]
    ec2.attach_internet_gateway(InternetGatewayId=igw_id, VpcId=vpc_id)

    rtb_id = ec2.create_route_table(VpcId=vpc_id)["RouteTable"]["RouteTableId"]
    ec2.associate_route_table(RouteTableId=rtb_id, SubnetId=public)
    ec2.create_route(
        RouteTableId=rtb_id, DestinationCidrBlock="0.0.0.0/0", GatewayId=igw_id
    )

    alloc_id = ec2.allocate_address(Domain="vpc")["AllocationId"]
    nat_id = ec2.create_nat_gateway(SubnetId=public, AllocationId=alloc_id)["NatGateway"][
        "NatGatewayId"
    ]

    peer_vpc_id = ec2.create_vpc(CidrBlock="10.1.0.0/16")["Vpc"]["VpcId"]
    pcx_id = ec2.create_vpc_peering_connection(VpcId=vpc_id, PeerVpcId=peer_vpc_id)[
        "VpcPeeringConnection"
    ]["VpcPeeringConnectionId"]

    vpce_id = ec2.create_vpc_endpoint(
        VpcId=vpc_id,
        ServiceName=f"com.amazonaws.{REGION}.s3",
        VpcEndpointType="Interface",
        SubnetIds=[private],
    )["VpcEndpoint"]["VpcEndpointId"]

    result = VpcCollector().collect(aws, ACCOUNT_ID, REGION, ctx)
    assert not result.errors

    vpc_arn = arn_for_vpc(REGION, ACCOUNT_ID, vpc_id)
    public_arn = arn_for_subnet(REGION, ACCOUNT_ID, public)
    private_arn = arn_for_subnet(REGION, ACCOUNT_ID, private)
    rtb_arn = arn_for_route_table(REGION, ACCOUNT_ID, rtb_id)

    assert_edge(result, vpc_arn, RelationType.CONTAINS, public_arn)
    assert_edge(result, vpc_arn, RelationType.CONTAINS, private_arn)
    assert_edge(result, arn_for_internet_gateway(REGION, ACCOUNT_ID, igw_id),
                RelationType.ATTACHED_TO, vpc_arn)
    assert_edge(result, arn_for_nat_gateway(REGION, ACCOUNT_ID, nat_id),
                RelationType.IN_SUBNET, public_arn)

    # explicit association on public, main-table fallback on private
    explicit = [e for e in result.edges
                if e.source_id == public_arn and e.relation == RelationType.ASSOCIATED_WITH
                and e.target_id == rtb_arn]
    assert explicit and explicit[0].properties["association_type"] == "explicit"
    main_fallback = [e for e in result.edges
                     if e.source_id == private_arn
                     and e.relation == RelationType.ASSOCIATED_WITH
                     and e.target_id != arn_for_network_acl(REGION, ACCOUNT_ID, "")
                     and "route-table" in e.target_id]
    assert main_fallback and main_fallback[0].properties["association_type"] == "main"

    # route to IGW with destination CIDR
    routes = [e for e in result.edges
              if e.source_id == rtb_arn and e.relation == RelationType.ROUTES_TO
              and e.target_id == arn_for_internet_gateway(REGION, ACCOUNT_ID, igw_id)]
    assert routes and routes[0].properties["destination_cidr"] == "0.0.0.0/0"

    # peering, both directions
    peer_vpc_arn = arn_for_vpc(REGION, ACCOUNT_ID, peer_vpc_id)
    assert_edge(result, vpc_arn, RelationType.PEERED_WITH, peer_vpc_arn)
    assert_edge(result, peer_vpc_arn, RelationType.PEERED_WITH, vpc_arn)
    pcx_nodes = nodes_of_type(result, "vpc-peering")
    assert arn_for_vpc_peering(REGION, ACCOUNT_ID, pcx_id) in {n.id for n in pcx_nodes}

    # endpoint: ENDPOINT_FOR aws-service + IN_SUBNET (interface type)
    vpce_arn = arn_for_vpc_endpoint(REGION, ACCOUNT_ID, vpce_id)
    assert_edge(result, vpce_arn, RelationType.ENDPOINT_FOR,
                awsservice_node_id(f"com.amazonaws.{REGION}.s3"))
    assert_edge(result, vpce_arn, RelationType.IN_SUBNET, private_arn)
    assert awsservice_node_id(f"com.amazonaws.{REGION}.s3") in {n.id for n in result.nodes}

    # NACL: subnets associated with the VPC default NACL
    nacl_nodes = nodes_of_type(result, "network-acl")
    assert nacl_nodes
    nacl_assocs = [e for e in result.edges
                   if e.relation == RelationType.ASSOCIATED_WITH
                   and "network-acl" in e.target_id]
    assert any(e.source_id == public_arn for e in nacl_assocs)

    vpc_ids = {n.id for n in nodes_of_type(result, "vpc")}
    assert {vpc_arn, peer_vpc_arn} <= vpc_ids  # ours + peer (+ moto's default VPC)
