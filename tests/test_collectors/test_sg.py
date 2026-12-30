import boto3

from atlas.collectors.base import CollectionContext
from atlas.collectors.sg import SecurityGroupCollector
from atlas.core.schema import (
    INTERNET_NODE_ID,
    RelationType,
    arn_for_security_group,
)
from tests.test_collectors.conftest import ACCOUNT_ID, REGION, nodes_of_type


def test_allows_direction_is_initiator_to_responder(
    aws: boto3.Session, ctx: CollectionContext
) -> None:
    ec2 = aws.client("ec2")
    vpc_id = ec2.create_vpc(CidrBlock="10.0.0.0/16")["Vpc"]["VpcId"]
    alb_sg = ec2.create_security_group(GroupName="alb", Description="alb", VpcId=vpc_id)[
        "GroupId"
    ]
    app_sg = ec2.create_security_group(GroupName="app", Description="app", VpcId=vpc_id)[
        "GroupId"
    ]

    # ingress rule on app_sg referencing alb_sg → edge alb_sg ALLOWS app_sg (ingress)
    ec2.authorize_security_group_ingress(
        GroupId=app_sg,
        IpPermissions=[
            {
                "IpProtocol": "tcp",
                "FromPort": 8080,
                "ToPort": 8080,
                "UserIdGroupPairs": [{"GroupId": alb_sg}],
            }
        ],
    )
    # ingress rule on alb_sg from the internet → edge cidr:0.0.0.0/0 ALLOWS alb_sg
    ec2.authorize_security_group_ingress(
        GroupId=alb_sg,
        IpPermissions=[
            {
                "IpProtocol": "tcp",
                "FromPort": 443,
                "ToPort": 443,
                "IpRanges": [{"CidrIp": "0.0.0.0/0"}],
            }
        ],
    )

    result = SecurityGroupCollector().collect(aws, ACCOUNT_ID, REGION, ctx)
    assert not result.errors

    alb_arn = arn_for_security_group(REGION, ACCOUNT_ID, alb_sg)
    app_arn = arn_for_security_group(REGION, ACCOUNT_ID, app_sg)

    sg_to_sg = [e for e in result.edges
                if e.source_id == alb_arn and e.target_id == app_arn
                and e.relation == RelationType.ALLOWS]
    assert len(sg_to_sg) == 1
    assert sg_to_sg[0].properties == {
        "direction": "ingress", "protocol": "tcp", "from_port": 8080, "to_port": 8080,
    }

    internet_edges = [e for e in result.edges
                      if e.source_id == INTERNET_NODE_ID and e.target_id == alb_arn]
    assert len(internet_edges) == 1
    assert internet_edges[0].properties["direction"] == "ingress"
    assert internet_edges[0].properties["from_port"] == 443

    # default egress-to-anywhere rule → sg ALLOWS cidr:0.0.0.0/0 (egress)
    egress = [e for e in result.edges
              if e.source_id == app_arn and e.target_id == INTERNET_NODE_ID
              and e.properties["direction"] == "egress"]
    assert egress

    # the internet CIDR node is emitted once
    cidr_nodes = nodes_of_type(result, "cidr")
    assert [n.id for n in cidr_nodes].count(INTERNET_NODE_ID) == 1
    internet_node = next(n for n in cidr_nodes if n.id == INTERNET_NODE_ID)
    assert internet_node.name == "internet"

    # raw rule set stored on the SG node (spec 7.3)
    sg_nodes = {n.id: n for n in nodes_of_type(result, "security-group")}
    assert "IpPermissions" in sg_nodes[app_arn].properties
