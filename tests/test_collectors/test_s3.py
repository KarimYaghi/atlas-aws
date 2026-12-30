import boto3

from atlas.collectors.base import CollectionContext
from atlas.collectors.s3 import S3Collector
from atlas.core.schema import arn_for_s3_bucket
from tests.test_collectors.conftest import ACCOUNT_ID, nodes_of_type


def test_s3_collector_region_and_security_config(
    aws: boto3.Session, ctx: CollectionContext
) -> None:
    s3 = aws.client("s3")
    s3_eu = boto3.Session(region_name="eu-west-1").client("s3")

    s3.create_bucket(Bucket="plain-bucket")
    s3_eu.create_bucket(
        Bucket="eu-bucket",
        CreateBucketConfiguration={"LocationConstraint": "eu-west-1"},
    )
    s3.put_bucket_tagging(
        Bucket="plain-bucket",
        Tagging={"TagSet": [{"Key": "env", "Value": "prod"}]},
    )
    s3.put_public_access_block(
        Bucket="plain-bucket",
        PublicAccessBlockConfiguration={
            "BlockPublicAcls": True,
            "IgnorePublicAcls": True,
            "BlockPublicPolicy": True,
            "RestrictPublicBuckets": True,
        },
    )
    s3.put_bucket_encryption(
        Bucket="plain-bucket",
        ServerSideEncryptionConfiguration={
            "Rules": [{"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"}}]
        },
    )

    result = S3Collector().collect(aws, ACCOUNT_ID, "global", ctx)
    assert not result.errors

    buckets = {n.id: n for n in nodes_of_type(result, "bucket")}
    plain = buckets[arn_for_s3_bucket("plain-bucket")]
    eu = buckets[arn_for_s3_bucket("eu-bucket")]

    # region resolved per bucket (spec 7.3)
    assert plain.region == "us-east-1"
    assert eu.region == "eu-west-1"

    assert plain.tags == {"env": "prod"}
    pab = plain.properties["PublicAccessBlockConfiguration"]
    assert pab["BlockPublicAcls"] is True
    enc = plain.properties["ServerSideEncryptionConfiguration"]
    assert enc["Rules"][0]["ApplyServerSideEncryptionByDefault"]["SSEAlgorithm"] == "AES256"

    # unconfigured bucket records explicit None, not missing keys
    assert eu.properties["PublicAccessBlockConfiguration"] is None
    assert eu.properties["ServerSideEncryptionConfiguration"] is None
