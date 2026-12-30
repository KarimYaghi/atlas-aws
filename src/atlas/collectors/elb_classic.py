"""Classic ELB collector (ELBv1).

Distinct from the ELBv2 collector (service "elbv2", ALB/NLB) — this covers the
legacy Classic Load Balancers under service "elb".

APIs called:  DescribeLoadBalancers
Nodes:        classic-load-balancer
Edges:        lb→IN_SUBNET (per subnet), lb→SECURED_BY (per security group),
              lb→TARGETS instance (per registered instance)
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
from atlas.core.schema import (
    RelationType,
    arn_for,
    arn_for_instance,
    arn_for_security_group,
    arn_for_subnet,
    json_safe,
    name_from,
)


@register_collector
class ElbClassicCollector(Collector):
    service = "elb"
    regional = True

    def collect(
        self, session: boto3.Session, account_id: str, region: str, ctx: CollectionContext
    ) -> CollectionResult:
        elb = client_for(session, "elb")
        f = ResourceFactory("elb", account_id, region, ctx)
        result = CollectionResult()

        for page in elb.get_paginator("describe_load_balancers").paginate():
            for lb in page["LoadBalancerDescriptions"]:
                lb_name = lb["LoadBalancerName"]
                lb_arn = arn_for(
                    "elasticloadbalancing", region, account_id, f"loadbalancer/{lb_name}"
                )
                result.nodes.append(
                    f.node(
                        lb_arn,
                        "classic-load-balancer",
                        name_from({}, lb_name),
                        arn=lb_arn,
                        state=(lb.get("Scheme") or "").lower(),
                        properties=json_safe(lb),
                    )
                )
                for subnet_id in lb.get("Subnets", []):
                    result.edges.append(
                        f.edge(
                            lb_arn,
                            RelationType.IN_SUBNET,
                            arn_for_subnet(region, account_id, subnet_id),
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
                for inst in lb.get("Instances", []):
                    if inst.get("InstanceId"):
                        result.edges.append(
                            f.edge(
                                lb_arn,
                                RelationType.TARGETS,
                                arn_for_instance(region, account_id, inst["InstanceId"]),
                            )
                        )

        return result
