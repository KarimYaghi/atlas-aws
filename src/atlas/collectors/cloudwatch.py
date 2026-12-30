"""CloudWatch collector.

APIs called:  cloudwatch:DescribeAlarms (paginator, "MetricAlarms"),
              logs:DescribeLogGroups (paginator, "logGroups")
Nodes:        cloudwatch-alarm, log-group
Edges:        none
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
class CloudWatchCollector(Collector):
    service = "cloudwatch"
    regional = True

    def collect(
        self, session: boto3.Session, account_id: str, region: str, ctx: CollectionContext
    ) -> CollectionResult:
        f = ResourceFactory("cloudwatch", account_id, region, ctx)
        result = CollectionResult()

        # --- alarms ---
        cw = client_for(session, "cloudwatch")
        try:
            for page in cw.get_paginator("describe_alarms").paginate():
                for alarm in page.get("MetricAlarms", []):
                    result.nodes.append(
                        f.node(
                            alarm["AlarmArn"],
                            "cloudwatch-alarm",
                            alarm["AlarmName"],
                            arn=alarm["AlarmArn"],
                            state=(alarm.get("StateValue") or "").lower(),
                            properties=json_safe(alarm),
                        )
                    )
        except ClientError:
            pass

        # --- log groups ---
        logs = client_for(session, "logs")
        try:
            for page in logs.get_paginator("describe_log_groups").paginate():
                for lg in page.get("logGroups", []):
                    result.nodes.append(
                        f.node(
                            lg["arn"],
                            "log-group",
                            lg["logGroupName"],
                            arn=lg["arn"],
                            properties=json_safe(lg),
                        )
                    )
        except ClientError:
            pass

        return result
