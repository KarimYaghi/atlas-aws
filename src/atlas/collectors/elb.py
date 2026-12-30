"""ELBv2 collector (ALB/NLB).

APIs called:  DescribeLoadBalancers, DescribeListeners, DescribeTargetGroups,
              DescribeTargetHealth, DescribeTags
Nodes:        load-balancer, listener, target-group
Edges:        lb→IN_SUBNET (per subnet), lb→SECURED_BY, lb→CONTAINS listener,
              listener→TARGETS target-group {port}, target-group→TARGETS
              instance|ip|lambda {port, health_state} from DescribeTargetHealth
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
    arn_for_security_group,
    arn_for_subnet,
    json_safe,
    make_ip_node,
    name_from,
    normalize_tags,
)


@register_collector
class ElbCollector(Collector):
    service = "elbv2"
    regional = True

    def collect(
        self, session: boto3.Session, account_id: str, region: str, ctx: CollectionContext
    ) -> CollectionResult:
        elbv2 = client_for(session, "elbv2")
        f = ResourceFactory("elbv2", account_id, region, ctx)
        result = CollectionResult()

        lbs: list[dict[str, Any]] = []
        for page in elbv2.get_paginator("describe_load_balancers").paginate():
            lbs.extend(page["LoadBalancers"])

        tgs: list[dict[str, Any]] = []
        for page in elbv2.get_paginator("describe_target_groups").paginate():
            tgs.extend(page["TargetGroups"])

        # Tags come from a separate API, 20 ARNs per call.
        tags_by_arn: dict[str, dict[str, str]] = {}
        arns = [lb["LoadBalancerArn"] for lb in lbs] + [tg["TargetGroupArn"] for tg in tgs]
        for chunk_start in range(0, len(arns), 20):
            chunk = arns[chunk_start : chunk_start + 20]
            for desc in elbv2.describe_tags(ResourceArns=chunk)["TagDescriptions"]:
                tags_by_arn[desc["ResourceArn"]] = normalize_tags(desc.get("Tags"))

        for lb in lbs:
            lb_arn = lb["LoadBalancerArn"]
            tags = tags_by_arn.get(lb_arn, {})
            result.nodes.append(
                f.node(
                    lb_arn,
                    "load-balancer",
                    name_from(tags, lb.get("LoadBalancerName")),
                    arn=lb_arn,
                    state=((lb.get("State") or {}).get("Code") or "").lower(),
                    tags=tags,
                    properties=json_safe(lb),
                )
            )
            for az in lb.get("AvailabilityZones", []):
                if az.get("SubnetId"):
                    result.edges.append(
                        f.edge(
                            lb_arn,
                            RelationType.IN_SUBNET,
                            arn_for_subnet(region, account_id, az["SubnetId"]),
                        )
                    )
            for sg_id in lb.get("SecurityGroups", []):
                result.edges.append(
                    f.edge(
                        lb_arn,
                        RelationType.SECURED_BY,
                        arn_for_security_group(region, account_id, sg_id),
                    )
                )

            # --- listeners per LB ---
            for page in elbv2.get_paginator("describe_listeners").paginate(
                LoadBalancerArn=lb_arn
            ):
                for listener in page["Listeners"]:
                    listener_arn = listener["ListenerArn"]
                    listener_name = f"{lb.get('LoadBalancerName', '')}:{listener.get('Port', '')}"
                    result.nodes.append(
                        f.node(
                            listener_arn,
                            "listener",
                            listener_name,
                            arn=listener_arn,
                            properties=json_safe(listener),
                        )
                    )
                    result.edges.append(
                        f.edge(lb_arn, RelationType.CONTAINS, listener_arn)
                    )
                    for tg_arn in _listener_target_groups(listener):
                        result.edges.append(
                            f.edge(
                                listener_arn,
                                RelationType.TARGETS,
                                tg_arn,
                                {"port": listener.get("Port")},
                            )
                        )

        # --- target groups + target health ---
        for tg in tgs:
            tg_arn = tg["TargetGroupArn"]
            tags = tags_by_arn.get(tg_arn, {})
            result.nodes.append(
                f.node(
                    tg_arn,
                    "target-group",
                    name_from(tags, tg.get("TargetGroupName")),
                    arn=tg_arn,
                    tags=tags,
                    properties=json_safe(tg),
                )
            )
            target_type = tg.get("TargetType", "instance")
            for health in elbv2.describe_target_health(TargetGroupArn=tg_arn)[
                "TargetHealthDescriptions"
            ]:
                target = health.get("Target") or {}
                target_id_raw = target.get("Id")
                if not target_id_raw:
                    continue
                if target_type == "instance" or target_id_raw.startswith("i-"):
                    target_node_id = arn_for_instance(region, account_id, target_id_raw)
                elif target_type == "lambda" or target_id_raw.startswith("arn:"):
                    target_node_id = target_id_raw
                else:  # ip targets → synthetic node
                    ip_node = make_ip_node(
                        target_id_raw, account_id, ctx.collected_at, ctx.run_id
                    )
                    result.nodes.append(ip_node)
                    target_node_id = ip_node.id
                result.edges.append(
                    f.edge(
                        tg_arn,
                        RelationType.TARGETS,
                        target_node_id,
                        {
                            "port": target.get("Port") or tg.get("Port"),
                            "health_state": (health.get("TargetHealth") or {}).get("State"),
                        },
                    )
                )

        return result


def _listener_target_groups(listener: dict[str, Any]) -> set[str]:
    """Target group ARNs a listener forwards to (default actions + forward config)."""
    tg_arns: set[str] = set()
    for action in listener.get("DefaultActions", []):
        if action.get("TargetGroupArn"):
            tg_arns.add(action["TargetGroupArn"])
        for tg in (action.get("ForwardConfig") or {}).get("TargetGroups", []):
            if tg.get("TargetGroupArn"):
                tg_arns.add(tg["TargetGroupArn"])
    return tg_arns
