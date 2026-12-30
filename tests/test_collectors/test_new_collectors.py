"""moto-backed tests for the full-collection expansion collectors.

Covers the collectors moto reliably supports — the point is to catch real
field-name / key bugs the parallel build could not verify against fake AWS.
Services moto does not implement (bedrock, global accelerator, app runner, msk,
waf, beanstalk) are exercised only through the registry/import smoke check
elsewhere; here we assert the collectors that CAN run produce the right nodes.
"""

import boto3

from atlas.collectors.base import CollectionContext
from atlas.collectors.cloudwatch import CloudWatchCollector
from atlas.collectors.dynamodb import DynamoDbCollector
from atlas.collectors.ecr import EcrCollector
from atlas.collectors.ecs import EcsCollector
from atlas.collectors.efs import EfsCollector
from atlas.collectors.eks import EksCollector
from atlas.collectors.elb_classic import ElbClassicCollector
from atlas.collectors.kinesis import KinesisCollector
from atlas.collectors.kms import KmsCollector
from atlas.collectors.redshift import RedshiftCollector
from atlas.collectors.route53 import Route53Collector
from atlas.collectors.secretsmanager import SecretsManagerCollector
from atlas.collectors.sns import SnsCollector
from atlas.collectors.sqs import SqsCollector
from tests.test_collectors.conftest import ACCOUNT_ID, REGION, nodes_of_type


def test_dynamodb(aws: boto3.Session, ctx: CollectionContext) -> None:
    aws.client("dynamodb").create_table(
        TableName="orders",
        KeySchema=[{"AttributeName": "id", "KeyType": "HASH"}],
        AttributeDefinitions=[{"AttributeName": "id", "AttributeType": "S"}],
        BillingMode="PAY_PER_REQUEST",
    )
    result = DynamoDbCollector().collect(aws, ACCOUNT_ID, REGION, ctx)
    assert not result.errors
    tables = nodes_of_type(result, "dynamodb-table")
    assert len(tables) == 1 and tables[0].name == "orders"
    assert tables[0].id.startswith("arn:aws:dynamodb:")


def test_sqs(aws: boto3.Session, ctx: CollectionContext) -> None:
    aws.client("sqs").create_queue(QueueName="jobs")
    result = SqsCollector().collect(aws, ACCOUNT_ID, REGION, ctx)
    assert not result.errors
    queues = nodes_of_type(result, "sqs-queue")
    assert len(queues) == 1 and queues[0].id.startswith("arn:aws:sqs:")


def test_sns(aws: boto3.Session, ctx: CollectionContext) -> None:
    aws.client("sns").create_topic(Name="alerts")
    result = SnsCollector().collect(aws, ACCOUNT_ID, REGION, ctx)
    assert not result.errors
    topics = nodes_of_type(result, "sns-topic")
    assert len(topics) == 1 and topics[0].id.startswith("arn:aws:sns:")


def test_kinesis(aws: boto3.Session, ctx: CollectionContext) -> None:
    aws.client("kinesis").create_stream(StreamName="events", ShardCount=1)
    result = KinesisCollector().collect(aws, ACCOUNT_ID, REGION, ctx)
    assert not result.errors
    streams = nodes_of_type(result, "kinesis-stream")
    assert len(streams) == 1 and streams[0].id.startswith("arn:aws:kinesis:")


def test_kms(aws: boto3.Session, ctx: CollectionContext) -> None:
    aws.client("kms").create_key()
    result = KmsCollector().collect(aws, ACCOUNT_ID, REGION, ctx)
    assert not result.errors
    keys = nodes_of_type(result, "kms-key")
    assert keys and all(k.id.startswith("arn:aws:kms:") for k in keys)


def test_secretsmanager(aws: boto3.Session, ctx: CollectionContext) -> None:
    aws.client("secretsmanager").create_secret(Name="db-password", SecretString="x")
    result = SecretsManagerCollector().collect(aws, ACCOUNT_ID, REGION, ctx)
    assert not result.errors
    secrets = nodes_of_type(result, "secret")
    assert len(secrets) == 1 and secrets[0].id.startswith("arn:aws:secretsmanager:")


def test_ecr(aws: boto3.Session, ctx: CollectionContext) -> None:
    aws.client("ecr").create_repository(repositoryName="app")
    result = EcrCollector().collect(aws, ACCOUNT_ID, REGION, ctx)
    assert not result.errors
    repos = nodes_of_type(result, "ecr-repository")
    assert len(repos) == 1 and repos[0].name in ("app", repos[0].id)


def test_ecs(aws: boto3.Session, ctx: CollectionContext) -> None:
    aws.client("ecs").create_cluster(clusterName="prod")
    result = EcsCollector().collect(aws, ACCOUNT_ID, REGION, ctx)
    assert not result.errors
    clusters = nodes_of_type(result, "ecs-cluster")
    assert len(clusters) == 1 and clusters[0].id.startswith("arn:aws:ecs:")


def test_redshift(aws: boto3.Session, ctx: CollectionContext) -> None:
    aws.client("redshift").create_cluster(
        ClusterIdentifier="analytics",
        NodeType="ra3.xlplus",
        MasterUsername="admin",
        MasterUserPassword="Sup3rSecret!",
        ClusterType="single-node",
    )
    result = RedshiftCollector().collect(aws, ACCOUNT_ID, REGION, ctx)
    assert not result.errors
    clusters = nodes_of_type(result, "redshift-cluster")
    assert len(clusters) == 1


def test_efs(aws: boto3.Session, ctx: CollectionContext) -> None:
    aws.client("efs").create_file_system(CreationToken="tok-1")
    result = EfsCollector().collect(aws, ACCOUNT_ID, REGION, ctx)
    assert not result.errors
    fs = nodes_of_type(result, "efs-file-system")
    assert len(fs) == 1 and fs[0].id.startswith("arn:aws:elasticfilesystem:")


def test_route53(aws: boto3.Session, ctx: CollectionContext) -> None:
    aws.client("route53").create_hosted_zone(Name="example.com", CallerReference="ref-1")
    result = Route53Collector().collect(aws, ACCOUNT_ID, "global", ctx)
    assert not result.errors
    zones = nodes_of_type(result, "route53-hosted-zone")
    assert len(zones) == 1 and zones[0].id.startswith("arn:aws:route53::")


def test_cloudwatch(aws: boto3.Session, ctx: CollectionContext) -> None:
    aws.client("logs").create_log_group(logGroupName="/app/prod")
    aws.client("cloudwatch").put_metric_alarm(
        AlarmName="cpu-high",
        MetricName="CPUUtilization",
        Namespace="AWS/EC2",
        Statistic="Average",
        Period=300,
        EvaluationPeriods=1,
        Threshold=80.0,
        ComparisonOperator="GreaterThanThreshold",
    )
    result = CloudWatchCollector().collect(aws, ACCOUNT_ID, REGION, ctx)
    assert not result.errors
    assert nodes_of_type(result, "log-group")
    assert nodes_of_type(result, "cloudwatch-alarm")


def test_eks(aws: boto3.Session, ctx: CollectionContext) -> None:
    ec2 = aws.client("ec2")
    vpc = ec2.create_vpc(CidrBlock="10.0.0.0/16")["Vpc"]["VpcId"]
    subnet = ec2.create_subnet(VpcId=vpc, CidrBlock="10.0.1.0/24")["Subnet"]["SubnetId"]
    role_arn = aws.client("iam").create_role(
        RoleName="eks-role",
        AssumeRolePolicyDocument='{"Version":"2012-10-17","Statement":[]}',
    )["Role"]["Arn"]
    aws.client("eks").create_cluster(
        name="prod-eks",
        roleArn=role_arn,
        resourcesVpcConfig={"subnetIds": [subnet]},
    )
    result = EksCollector().collect(aws, ACCOUNT_ID, REGION, ctx)
    assert not result.errors
    clusters = nodes_of_type(result, "eks-cluster")
    assert len(clusters) == 1


def test_classic_elb(aws: boto3.Session, ctx: CollectionContext) -> None:
    ec2 = aws.client("ec2")
    vpc = ec2.create_vpc(CidrBlock="10.0.0.0/16")["Vpc"]["VpcId"]
    subnet = ec2.create_subnet(VpcId=vpc, CidrBlock="10.0.1.0/24")["Subnet"]["SubnetId"]
    aws.client("elb").create_load_balancer(
        LoadBalancerName="legacy-lb",
        Listeners=[{"Protocol": "HTTP", "LoadBalancerPort": 80, "InstancePort": 80}],
        Subnets=[subnet],
    )
    result = ElbClassicCollector().collect(aws, ACCOUNT_ID, REGION, ctx)
    assert not result.errors
    lbs = nodes_of_type(result, "classic-load-balancer")
    assert len(lbs) == 1 and lbs[0].name == "legacy-lb"
