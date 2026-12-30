import boto3

from atlas.collectors.asg import AsgCollector
from atlas.collectors.base import CollectionContext
from atlas.core.schema import RelationType, arn_for_instance, arn_for_launch_template
from tests.test_collectors.conftest import ACCOUNT_ID, REGION, assert_edge, nodes_of_type


def test_asg_collector_membership_and_targets(
    aws: boto3.Session, ctx: CollectionContext
) -> None:
    ec2 = aws.client("ec2")
    elbv2 = aws.client("elbv2")
    autoscaling = aws.client("autoscaling")

    vpc_id = ec2.create_vpc(CidrBlock="10.0.0.0/16")["Vpc"]["VpcId"]
    subnet_id = ec2.create_subnet(
        VpcId=vpc_id, CidrBlock="10.0.1.0/24", AvailabilityZone=f"{REGION}a"
    )["Subnet"]["SubnetId"]

    ami_id = ec2.describe_images(Owners=["amazon"])["Images"][0]["ImageId"]
    lt = ec2.create_launch_template(
        LaunchTemplateName="web-lt",
        LaunchTemplateData={"ImageId": ami_id, "InstanceType": "t3.micro"},
    )["LaunchTemplate"]

    tg_arn = elbv2.create_target_group(
        Name="web-tg", Protocol="HTTP", Port=8080, VpcId=vpc_id, TargetType="instance"
    )["TargetGroups"][0]["TargetGroupArn"]

    autoscaling.create_auto_scaling_group(
        AutoScalingGroupName="web-asg",
        LaunchTemplate={"LaunchTemplateId": lt["LaunchTemplateId"], "Version": "$Latest"},
        MinSize=1,
        MaxSize=2,
        DesiredCapacity=1,
        VPCZoneIdentifier=subnet_id,
        TargetGroupARNs=[tg_arn],
    )

    result = AsgCollector().collect(aws, ACCOUNT_ID, REGION, ctx)
    assert not result.errors

    asgs = nodes_of_type(result, "auto-scaling-group")
    assert len(asgs) == 1
    asg_arn = asgs[0].id
    assert asgs[0].name == "web-asg"
    assert asgs[0].properties["TargetGroupARNs"] == [tg_arn]

    lts = nodes_of_type(result, "launch-template")
    assert len(lts) == 1
    lt_arn = arn_for_launch_template(REGION, ACCOUNT_ID, lt["LaunchTemplateId"])
    assert lts[0].id == lt_arn

    # ASG has one running instance → MEMBER_OF edge
    instances = autoscaling.describe_auto_scaling_groups(
        AutoScalingGroupNames=["web-asg"]
    )["AutoScalingGroups"][0]["Instances"]
    assert len(instances) == 1
    assert_edge(result, arn_for_instance(REGION, ACCOUNT_ID, instances[0]["InstanceId"]),
                RelationType.MEMBER_OF, asg_arn)

    launched = [e for e in result.edges
                if e.source_id == asg_arn and e.relation == RelationType.LAUNCHED_FROM]
    assert launched and launched[0].target_id == lt_arn
    assert launched[0].properties["version"] == "$Latest"

    assert_edge(result, asg_arn, RelationType.TARGETS, tg_arn)
