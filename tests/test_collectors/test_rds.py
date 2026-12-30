import boto3

from atlas.collectors.base import CollectionContext
from atlas.collectors.rds import RdsCollector
from atlas.core.schema import (
    RelationType,
    arn_for_db_instance,
    arn_for_security_group,
    arn_for_subnet,
)
from tests.test_collectors.conftest import ACCOUNT_ID, REGION, assert_edge, nodes_of_type


def test_rds_collector(aws: boto3.Session, ctx: CollectionContext) -> None:
    ec2 = aws.client("ec2")
    rds = aws.client("rds")

    vpc_id = ec2.create_vpc(CidrBlock="10.0.0.0/16")["Vpc"]["VpcId"]
    subnet_a = ec2.create_subnet(
        VpcId=vpc_id, CidrBlock="10.0.1.0/24", AvailabilityZone=f"{REGION}a"
    )["Subnet"]["SubnetId"]
    subnet_b = ec2.create_subnet(
        VpcId=vpc_id, CidrBlock="10.0.2.0/24", AvailabilityZone=f"{REGION}b"
    )["Subnet"]["SubnetId"]
    sg_id = ec2.create_security_group(GroupName="db", Description="db", VpcId=vpc_id)["GroupId"]

    rds.create_db_subnet_group(
        DBSubnetGroupName="main",
        DBSubnetGroupDescription="main",
        SubnetIds=[subnet_a, subnet_b],
    )
    rds.create_db_instance(
        DBInstanceIdentifier="app-db",
        DBInstanceClass="db.t3.micro",
        Engine="postgres",
        DBSubnetGroupName="main",
        VpcSecurityGroupIds=[sg_id],
        AllocatedStorage=20,
        MasterUsername="admin",
        MasterUserPassword="secret123",
    )
    rds.create_db_snapshot(DBSnapshotIdentifier="app-db-snap", DBInstanceIdentifier="app-db")

    result = RdsCollector().collect(aws, ACCOUNT_ID, REGION, ctx)
    assert not result.errors

    db_arn = arn_for_db_instance(REGION, ACCOUNT_ID, "app-db")
    dbs = nodes_of_type(result, "db-instance")
    assert len(dbs) == 1 and dbs[0].id == db_arn

    # one IN_SUBNET edge per subnet in the subnet group (spec 7.3)
    assert_edge(result, db_arn, RelationType.IN_SUBNET,
                arn_for_subnet(REGION, ACCOUNT_ID, subnet_a))
    assert_edge(result, db_arn, RelationType.IN_SUBNET,
                arn_for_subnet(REGION, ACCOUNT_ID, subnet_b))
    assert_edge(result, db_arn, RelationType.SECURED_BY,
                arn_for_security_group(REGION, ACCOUNT_ID, sg_id))

    # moto also emits an automated system snapshot — find our manual one
    snaps = [n for n in nodes_of_type(result, "db-snapshot") if n.name == "app-db-snap"]
    assert len(snaps) == 1
    assert_edge(result, snaps[0].id, RelationType.SNAPSHOT_OF, db_arn)

    assert len(nodes_of_type(result, "db-subnet-group")) == 1
