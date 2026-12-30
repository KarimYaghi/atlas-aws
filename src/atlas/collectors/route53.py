"""Route 53 collector (global).

APIs called:  ListHostedZones
Nodes:        route53-hosted-zone
Edges:        none — record sets are too numerous to materialize, so
              ListResourceRecordSets is deliberately NOT called.

`record_set_count` is surfaced from the zone summary so the count is available
without enumerating individual records.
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
from atlas.core.schema import arn_for_global, json_safe


@register_collector
class Route53Collector(Collector):
    service = "route53"
    regional = False

    def collect(
        self, session: boto3.Session, account_id: str, region: str, ctx: CollectionContext
    ) -> CollectionResult:
        route53 = client_for(session, "route53")
        f = ResourceFactory("route53", account_id, "global", ctx)
        result = CollectionResult()

        for page in route53.get_paginator("list_hosted_zones").paginate():
            for zone in page.get("HostedZones", []):
                zone_id = zone["Id"].split("/")[-1]  # "/hostedzone/Z123" → "Z123"
                zone_arn = arn_for_global("route53", account_id, "hostedzone/" + zone_id)
                properties = json_safe(zone)
                properties["record_set_count"] = zone.get("ResourceRecordSetCount")
                result.nodes.append(
                    f.node(
                        zone_arn,
                        "route53-hosted-zone",
                        zone["Name"],
                        arn=zone_arn,
                        properties=properties,
                    )
                )

        return result
