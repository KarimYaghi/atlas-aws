import boto3

from atlas.collectors.base import CollectionContext
from atlas.collectors.elb import ElbCollector
from atlas.core.schema import (
    RelationType,
    arn_for_instance,
    arn_for_security_group,
    arn_for_subnet,
)
from tests.test_collectors.conftest import ACCOUNT_ID, REGION, assert_edge, nodes_of_type


def test_elb_collector_chain(aws: boto3.Session, ctx: CollectionContext) -> None:
    ec2 = aws.client("ec2")
    elbv2 = aws.client("elbv2")

    vpc_id = ec2.create_vpc(CidrBlock="10.0.0.0/16")["Vpc"]["VpcId"]
    subnet_a = ec2.create_subnet(
        VpcId=vpc_id, CidrBlock="10.0.1.0/24", AvailabilityZone=f"{REGION}a"
    )["Subnet"]["SubnetId"]
    subnet_b = ec2.create_subnet(
        VpcId=vpc_id, CidrBlock="10.0.2.0/24", AvailabilityZone=f"{REGION}b"
    )["Subnet"]["SubnetId"]
    sg_id = ec2.create_security_group(GroupName="alb", Description="alb", VpcId=vpc_id)[
        "GroupId"
    ]

    lb_arn = elbv2.create_load_balancer(
        Name="web-alb", Subnets=[subnet_a, subnet_b], SecurityGroups=[sg_id], Type="application"
    )["LoadBalancers"][0]["LoadBalancerArn"]

    tg_arn = elbv2.create_target_group(
        Name="web-tg", Protocol="HTTP", Port=8080, VpcId=vpc_id, TargetType="instance"
    )["TargetGroups"][0]["TargetGroupArn"]

    listener_arn = elbv2.create_listener(
        LoadBalancerArn=lb_arn,
        Protocol="HTTP",
        Port=80,
        DefaultActions=[{"Type": "forward", "TargetGroupArn": tg_arn}],
    )["Listeners"][0]["ListenerArn"]

    ami_id = ec2.describe_images(Owners=["amazon"])["Images"][0]["ImageId"]
    iid = ec2.run_instances(ImageId=ami_id, MinCount=1, MaxCount=1, SubnetId=subnet_a)[
        "Instances"
    ][0]["InstanceId"]
    elbv2.register_targets(TargetGroupArn=tg_arn, Targets=[{"Id": iid, "Port": 8080}])

    result = ElbCollector().collect(aws, ACCOUNT_ID, REGION, ctx)
    assert not result.errors

    assert len(nodes_of_type(result, "load-balancer")) == 1
    assert len(nodes_of_type(result, "listener")) == 1
    assert len(nodes_of_type(result, "target-group")) == 1

    assert_edge(result, lb_arn, RelationType.IN_SUBNET,
                arn_for_subnet(REGION, ACCOUNT_ID, subnet_a))
    assert_edge(result, lb_arn, RelationType.IN_SUBNET,
                arn_for_subnet(REGION, ACCOUNT_ID, subnet_b))
    assert_edge(result, lb_arn, RelationType.SECURED_BY,
                arn_for_security_group(REGION, ACCOUNT_ID, sg_id))
    assert_edge(result, lb_arn, RelationType.CONTAINS, listener_arn)

    listener_edges = [e for e in result.edges
                      if e.source_id == listener_arn and e.relation == RelationType.TARGETS]
    assert listener_edges and listener_edges[0].target_id == tg_arn
    assert listener_edges[0].properties["port"] == 80

    tg_edges = [e for e in result.edges
                if e.source_id == tg_arn and e.relation == RelationType.TARGETS]
    assert tg_edges and tg_edges[0].target_id == arn_for_instance(REGION, ACCOUNT_ID, iid)
    assert tg_edges[0].properties["port"] == 8080
    assert tg_edges[0].properties["health_state"] is not None
