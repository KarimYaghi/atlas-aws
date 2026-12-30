"""Service-status collector (Phase 5, spec Section 3).

Runs the six enablement detection probes per region and stores each result as
a node: service `account-config`, resource_type `service-status`. Service
status becomes graph data — it lands in the inventory, the agent can answer
questions about it via existing tools, and Phase 6 diffing shows "GuardDuty
was enabled on the 14th" for free.
"""

import boto3

from atlas.collectors.base import (
    CollectionContext,
    CollectionResult,
    Collector,
    ResourceFactory,
    register_collector,
)
from atlas.enablement.probes import PROBES

DISPLAY_NAMES = {
    "guardduty": "GuardDuty",
    "config": "AWS Config",
    "cloudtrail": "CloudTrail",
    "securityhub": "Security Hub",
    "inspector": "Inspector",
    "access_analyzer": "IAM Access Analyzer",
}


@register_collector
class ServiceStatusCollector(Collector):
    service = "account-config"
    regional = True

    def collect(
        self, session: boto3.Session, account_id: str, region: str, ctx: CollectionContext
    ) -> CollectionResult:
        f = ResourceFactory("account-config", account_id, region, ctx)
        result = CollectionResult()
        for key, probe in PROBES.items():
            # probes never raise — errors become status "unknown" in the result
            probe_result = probe(session, region)
            node_id = (
                f"arn:atlas:account-config:{region}:{account_id}:service-status/{key}"
            )
            result.nodes.append(
                f.node(
                    node_id,
                    "service-status",
                    DISPLAY_NAMES.get(key, key),
                    state=probe_result.status,
                    properties=probe_result.model_dump(),
                )
            )
        return result
