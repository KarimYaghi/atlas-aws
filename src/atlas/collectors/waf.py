"""WAFv2 collector.

APIs called:  ListWebACLs (Scope=REGIONAL always; Scope=CLOUDFRONT only in
              us-east-1, where the global/CloudFront ACLs live)
Nodes:        waf-web-acl (properties record the scope)
Edges:        none

Each ListWebACLs call is guarded independently so a failure in one scope does
not drop the other.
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
from atlas.core.schema import json_safe


@register_collector
class WafCollector(Collector):
    service = "wafv2"
    regional = True

    def collect(
        self, session: boto3.Session, account_id: str, region: str, ctx: CollectionContext
    ) -> CollectionResult:
        wafv2 = client_for(session, "wafv2")
        f = ResourceFactory("wafv2", account_id, region, ctx)
        result = CollectionResult()

        # CLOUDFRONT-scoped ACLs are only visible from us-east-1.
        scopes = ["REGIONAL"]
        if region == "us-east-1":
            scopes.append("CLOUDFRONT")

        for scope in scopes:
            try:
                resp = wafv2.list_web_acls(Scope=scope)
            except ClientError:
                continue
            for acl in resp.get("WebACLs", []):
                acl_arn = acl["ARN"]
                properties = json_safe(acl)
                properties["scope"] = scope
                result.nodes.append(
                    f.node(
                        acl_arn,
                        "waf-web-acl",
                        acl["Name"],
                        arn=acl_arn,
                        properties=properties,
                    )
                )

        return result
