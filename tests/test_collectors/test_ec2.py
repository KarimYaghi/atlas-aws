import boto3

from atlas.collectors.base import CollectionContext
from atlas.collectors.ec2 import Ec2Collector
from atlas.core.schema import (
    RelationType,
    arn_for_eip,
    arn_for_eni,
    arn_for_image,
    arn_for_instance,
    arn_for_security_group,
    arn_for_snapshot,
    arn_for_subnet,
    arn_for_volume,
)
from tests.test_collectors.conftest import ACCOUNT_ID, REGION, assert_edge, nodes_of_type


def test_ec2_collector_nodes_and_edges(aws: boto3.Session, ctx: CollectionContext) -> None:
    ec2 = aws.client("ec2")
    vpc_id = ec2.create_vpc(CidrBlock="10.0.0.0/16")["Vpc"]["VpcId"]
    subnet_id = ec2.create_subnet(VpcId=vpc_id, CidrBlock="10.0.1.0/24")["Subnet"]["SubnetId"]
    sg_id = ec2.create_security_group(GroupName="web", Description="web", VpcId=vpc_id)[
        "GroupId"
    ]
    ami_id = ec2.describe_images(Owners=["amazon"])["Images"][0]["ImageId"]
    instance = ec2.run_instances(
        ImageId=ami_id,
        MinCount=1,
        MaxCount=1,
        SubnetId=subnet_id,
        SecurityGroupIds=[sg_id],
        TagSpecifications=[
            {"ResourceType": "instance", "Tags": [{"Key": "Name", "Value": "web-1"}]}
        ],
    )["Instances"][0]
    iid = instance["InstanceId"]

    volume_id = ec2.create_volume(AvailabilityZone=f"{REGION}a", Size=8)["VolumeId"]
    ec2.attach_volume(VolumeId=volume_id, InstanceId=iid, Device="/dev/sdf")
    snapshot_id = ec2.create_snapshot(VolumeId=volume_id)["SnapshotId"]

    alloc = ec2.allocate_address(Domain="vpc")
    ec2.associate_address(InstanceId=iid, AllocationId=alloc["AllocationId"])
    eni_id = ec2.describe_addresses()["Addresses"][0]["NetworkInterfaceId"]

    result = Ec2Collector().collect(aws, ACCOUNT_ID, REGION, ctx)
    assert not result.errors

    instance_arn = arn_for_instance(REGION, ACCOUNT_ID, iid)
    instances = nodes_of_type(result, "instance")
    assert len(instances) == 1
    assert instances[0].id == instance_arn
    assert instances[0].name == "web-1"
    assert instances[0].state == "running"
    assert instances[0].tags == {"Name": "web-1"}
    assert instances[0].properties["InstanceId"] == iid  # full raw metadata kept

    # membership/attachment edges (spec 7.3)
    assert_edge(result, instance_arn, RelationType.IN_SUBNET,
                arn_for_subnet(REGION, ACCOUNT_ID, subnet_id))
    assert_edge(result, instance_arn, RelationType.SECURED_BY,
                arn_for_security_group(REGION, ACCOUNT_ID, sg_id))
    assert_edge(result, instance_arn, RelationType.LAUNCHED_FROM,
                arn_for_image(REGION, ACCOUNT_ID, ami_id))
    assert_edge(result, arn_for_volume(REGION, ACCOUNT_ID, volume_id),
                RelationType.ATTACHED_TO, instance_arn)
    assert_edge(result, arn_for_snapshot(REGION, ACCOUNT_ID, snapshot_id),
                RelationType.SNAPSHOT_OF, arn_for_volume(REGION, ACCOUNT_ID, volume_id))
    assert_edge(result, arn_for_eip(REGION, ACCOUNT_ID, alloc["AllocationId"]),
                RelationType.ATTACHED_TO, arn_for_eni(REGION, ACCOUNT_ID, eni_id))

    # attachment properties carry the device
    vol_edges = [e for e in result.edges
                 if e.relation == RelationType.ATTACHED_TO
                 and e.source_id == arn_for_volume(REGION, ACCOUNT_ID, volume_id)]
    assert vol_edges[0].properties["device"] == "/dev/sdf"

    assert len(nodes_of_type(result, "volume")) >= 1
    assert len(nodes_of_type(result, "eni")) >= 1
    # moto pre-seeds snapshots for its canned AMIs — just require ours present
    snapshot_ids = {n.id for n in nodes_of_type(result, "snapshot")}
    assert arn_for_snapshot(REGION, ACCOUNT_ID, snapshot_id) in snapshot_ids
    assert len(nodes_of_type(result, "eip")) == 1
