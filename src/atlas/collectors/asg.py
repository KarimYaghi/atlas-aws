"""Auto Scaling collector.

APIs called:  DescribeAutoScalingGroups (autoscaling),
              DescribeLaunchTemplates (ec2)
Nodes:        auto-scaling-group, launch-template
Edges:        instance→MEMBER_OF asg, asg→LAUNCHED_FROM launch-template
              {version}, asg→TARGETS target-group (closes the
              instance→ASG→TG→ALB chain from both ends, spec 7.3)
"""

from typing import Any

import boto3

from atlas.aws.sessions import client_for
from atlas.collectors.base import (
    CollectionContext,
    CollectionResult,
    Collector,
    ResourceFactory,
    register_collector,
)
from atlas.core.schema import (
    RelationType,
    arn_for_instance,
    arn_for_launch_template,
    json_safe,
    name_from,
    normalize_tags,
)


@register_collector
class AsgCollector(Collector):
    service = "autoscaling"
    regional = True

    def collect(
        self, session: boto3.Session, account_id: str, region: str, ctx: CollectionContext
    ) -> CollectionResult:
        autoscaling = client_for(session, "autoscaling")
        ec2 = client_for(session, "ec2")
        f = ResourceFactory("autoscaling", account_id, region, ctx)
        result = CollectionResult()

        # --- launch templates (nodes only; ASGs link to them below) ---
        for page in ec2.get_paginator("describe_launch_templates").paginate():
            for lt in page["LaunchTemplates"]:
                lt_arn = arn_for_launch_template(region, account_id, lt["LaunchTemplateId"])
                tags = normalize_tags(lt.get("Tags"))
                result.nodes.append(
                    f.node(
                        lt_arn,
                        "launch-template",
                        name_from(tags, lt.get("LaunchTemplateName"), lt["LaunchTemplateId"]),
                        arn=lt_arn,
                        tags=tags,
                        properties=json_safe(lt),
                    )
                )

        lt_arn_by_name: dict[str, str] = {}
        for node in result.nodes:
            if node.resource_type == "launch-template":
                lt_arn_by_name[node.properties.get("LaunchTemplateName", "")] = node.id

        # --- auto scaling groups ---
        for page in autoscaling.get_paginator("describe_auto_scaling_groups").paginate():
            for asg in page["AutoScalingGroups"]:
                asg_arn = asg["AutoScalingGroupARN"]
                tags = {t["Key"]: t.get("Value", "") for t in asg.get("Tags", [])}
                result.nodes.append(
                    f.node(
                        asg_arn,
                        "auto-scaling-group",
                        name_from(tags, asg.get("AutoScalingGroupName")),
                        arn=asg_arn,
                        tags=tags,
                        properties=json_safe(asg),  # includes TargetGroupARNs (spec 7.3)
                    )
                )
                for inst in asg.get("Instances", []):
                    result.edges.append(
                        f.edge(
                            arn_for_instance(region, account_id, inst["InstanceId"]),
                            RelationType.MEMBER_OF,
                            asg_arn,
                        )
                    )
                lt_spec = _launch_template_spec(asg)
                if lt_spec:
                    lt_id = lt_spec.get("LaunchTemplateId")
                    target = (
                        arn_for_launch_template(region, account_id, lt_id)
                        if lt_id
                        else lt_arn_by_name.get(lt_spec.get("LaunchTemplateName", ""))
                    )
                    if target:
                        result.edges.append(
                            f.edge(
                                asg_arn,
                                RelationType.LAUNCHED_FROM,
                                target,
                                {"version": lt_spec.get("Version")},
                            )
                        )
                for tg_arn in asg.get("TargetGroupARNs", []):
                    result.edges.append(f.edge(asg_arn, RelationType.TARGETS, tg_arn))

        return result


def _launch_template_spec(asg: dict[str, Any]) -> dict[str, Any] | None:
    """LaunchTemplate spec directly on the ASG or inside a MixedInstancesPolicy."""
    direct: dict[str, Any] | None = asg.get("LaunchTemplate")
    if direct:
        return direct
    mip = asg.get("MixedInstancesPolicy") or {}
    spec: dict[str, Any] | None = (mip.get("LaunchTemplate") or {}).get(
        "LaunchTemplateSpecification"
    )
    return spec
