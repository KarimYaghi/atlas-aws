"""CloudFront collector (global).

APIs called:  ListDistributions
Nodes:        cloudfront-distribution
Edges:        cloudfront-distribution→DISTRIBUTES bucket (one per S3 origin)

Only S3 origins are linked — a CloudFront origin DomainName like
`my-bucket.s3.us-east-1.amazonaws.com` or `my-bucket.s3.amazonaws.com` maps to
the bucket `my-bucket` (the domain's first label). Non-S3 origins (ALB, custom)
are skipped in this pass.
"""

import boto3

from atlas.aws.sessions import client_for
from atlas.collectors.base import (
    CollectionContext,
    CollectionResult,
    Collector,
    ResourceFactory,
    register_collector,
)
from atlas.core.schema import RelationType, arn_for_s3_bucket, json_safe


@register_collector
class CloudFrontCollector(Collector):
    service = "cloudfront"
    regional = False

    def collect(
        self, session: boto3.Session, account_id: str, region: str, ctx: CollectionContext
    ) -> CollectionResult:
        cloudfront = client_for(session, "cloudfront")
        f = ResourceFactory("cloudfront", account_id, "global", ctx)
        result = CollectionResult()

        for page in cloudfront.get_paginator("list_distributions").paginate():
            for dist in (page.get("DistributionList") or {}).get("Items", []):
                dist_arn = dist["ARN"]
                result.nodes.append(
                    f.node(
                        dist_arn,
                        "cloudfront-distribution",
                        dist.get("DomainName") or "",
                        arn=dist_arn,
                        state=(dist.get("Status") or "").lower(),
                        properties=json_safe(dist),
                    )
                )
                for origin in (dist.get("Origins") or {}).get("Items", []):
                    domain = origin.get("DomainName") or ""
                    if ".s3." in domain or domain.endswith(".s3.amazonaws.com"):
                        bucket = domain.split(".")[0]
                        result.edges.append(
                            f.edge(
                                dist_arn,
                                RelationType.DISTRIBUTES,
                                arn_for_s3_bucket(bucket),
                            )
                        )

        return result
