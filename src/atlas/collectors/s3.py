"""S3 collector (global — buckets are listed once, region resolved per bucket).

APIs called:  ListBuckets, GetBucketLocation, GetBucketTagging,
              GetPublicAccessBlock, GetBucketEncryption
Nodes:        bucket (node.region = the bucket's real region, spec 7.3)
Edges:        none in Phase 1

properties MUST include public access block + encryption config (spec 7.3);
missing configurations are recorded as None rather than omitted.
"""

import boto3
from botocore.exceptions import ClientError

from atlas.aws.sessions import client_for
from atlas.collectors.base import (
    CollectionContext,
    CollectionResult,
    Collector,
    ResourceFactory,
    register_collector,
)
from atlas.core.schema import arn_for_s3_bucket, json_safe, name_from

# GetBucketLocation returns odd legacy values for two regions.
_LOCATION_ALIASES = {None: "us-east-1", "": "us-east-1", "EU": "eu-west-1"}


@register_collector
class S3Collector(Collector):
    service = "s3"
    regional = False  # one pass, region resolved per bucket

    def collect(
        self, session: boto3.Session, account_id: str, region: str, ctx: CollectionContext
    ) -> CollectionResult:
        s3 = client_for(session, "s3")
        f = ResourceFactory("s3", account_id, region, ctx)
        result = CollectionResult()

        for bucket in s3.list_buckets().get("Buckets", []):
            name = bucket["Name"]
            bucket_arn = arn_for_s3_bucket(name)

            try:
                location = s3.get_bucket_location(Bucket=name).get("LocationConstraint")
                bucket_region = _LOCATION_ALIASES.get(location, location) or "us-east-1"
            except ClientError:
                bucket_region = "us-east-1"

            tags: dict[str, str] = {}
            try:
                tag_set = s3.get_bucket_tagging(Bucket=name).get("TagSet", [])
                tags = {t["Key"]: t.get("Value", "") for t in tag_set}
            except ClientError:
                pass  # NoSuchTagSet — bucket simply has no tags

            try:
                public_access_block = s3.get_public_access_block(Bucket=name)[
                    "PublicAccessBlockConfiguration"
                ]
            except ClientError:
                public_access_block = None

            try:
                encryption = s3.get_bucket_encryption(Bucket=name)[
                    "ServerSideEncryptionConfiguration"
                ]
            except ClientError:
                encryption = None

            properties = json_safe(bucket)
            properties["PublicAccessBlockConfiguration"] = json_safe(public_access_block)
            properties["ServerSideEncryptionConfiguration"] = json_safe(encryption)

            result.nodes.append(
                f.node(
                    bucket_arn,
                    "bucket",
                    name_from(tags, name),
                    arn=bucket_arn,
                    tags=tags,
                    properties=properties,
                    region=bucket_region,
                )
            )

        return result
