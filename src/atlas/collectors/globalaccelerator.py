"""Global Accelerator collector (global).

APIs called:  ListAccelerators
Nodes:        global-accelerator
Edges:        none

Global Accelerator's control plane lives only in us-west-2, so this collector's
us-east-1 session may not reach it. The whole listing is wrapped in try/except
and returns whatever succeeded (empty is a valid result).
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
class GlobalAcceleratorCollector(Collector):
    service = "globalaccelerator"
    regional = False

    def collect(
        self, session: boto3.Session, account_id: str, region: str, ctx: CollectionContext
    ) -> CollectionResult:
        f = ResourceFactory("globalaccelerator", account_id, "global", ctx)
        result = CollectionResult()

        try:
            ga = client_for(session, "globalaccelerator")
            for page in ga.get_paginator("list_accelerators").paginate():
                for acc in page.get("Accelerators", []):
                    acc_arn = acc["AcceleratorArn"]
                    result.nodes.append(
                        f.node(
                            acc_arn,
                            "global-accelerator",
                            acc.get("Name") or acc_arn,
                            arn=acc_arn,
                            state=(acc.get("Status") or "").lower(),
                            properties=json_safe(acc),
                        )
                    )
        except ClientError:
            pass  # control plane unreachable from this region — return partial

        return result
