"""AWS Config collector.

APIs called:  config:DescribeConfigRules ("ConfigRules"),
              config:DescribeConfigurationRecorders ("ConfigurationRecorders")
Nodes:        config-rule, config-recorder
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
from atlas.core.schema import arn_for, json_safe


@register_collector
class ConfigCollector(Collector):
    service = "config"
    regional = True

    def collect(
        self, session: boto3.Session, account_id: str, region: str, ctx: CollectionContext
    ) -> CollectionResult:
        config = client_for(session, "config")
        f = ResourceFactory("config", account_id, region, ctx)
        result = CollectionResult()

        # --- config rules ---
        try:
            for page in config.get_paginator("describe_config_rules").paginate():
                for rule in page.get("ConfigRules", []):
                    result.nodes.append(
                        f.node(
                            rule["ConfigRuleArn"],
                            "config-rule",
                            rule["ConfigRuleName"],
                            arn=rule["ConfigRuleArn"],
                            state=(rule.get("ConfigRuleState") or "").lower(),
                            properties=json_safe(rule),
                        )
                    )
        except ClientError:
            pass

        # --- configuration recorders (no paginator) ---
        try:
            recorders = config.describe_configuration_recorders()
            for rec in recorders.get("ConfigurationRecorders", []):
                rec_arn = arn_for("config", region, account_id, "config-recorder/" + rec["name"])
                result.nodes.append(
                    f.node(
                        rec_arn,
                        "config-recorder",
                        rec["name"],
                        arn=rec_arn,
                        properties=json_safe(rec),
                    )
                )
        except ClientError:
            pass

        return result
