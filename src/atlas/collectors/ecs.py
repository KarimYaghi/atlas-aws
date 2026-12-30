"""ECS collector.

APIs called:  ListClusters, DescribeClusters, ListServices, DescribeServices
Nodes:        ecs-cluster, ecs-service
Edges:        cluster→CONTAINS service; service→IN_SUBNET (per subnet),
              service→SECURED_BY (per sg) from the awsvpc network config;
              service→USES taskDefinition; service→TARGETS (per load-balancer
              target group)
"""

from typing import Any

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
from atlas.core.schema import (
    RelationType,
    arn_for_security_group,
    arn_for_subnet,
    json_safe,
    name_from,
)


@register_collector
class EcsCollector(Collector):
    service = "ecs"
    regional = True

    def collect(
        self, session: boto3.Session, account_id: str, region: str, ctx: CollectionContext
    ) -> CollectionResult:
        ecs = client_for(session, "ecs")
        f = ResourceFactory("ecs", account_id, region, ctx)
        result = CollectionResult()

        cluster_arns: list[str] = []
        for page in ecs.get_paginator("list_clusters").paginate():
            cluster_arns.extend(page.get("clusterArns", []))

        clusters: list[dict[str, Any]] = []
        for start in range(0, len(cluster_arns), 100):
            batch = cluster_arns[start : start + 100]
            try:
                resp = ecs.describe_clusters(clusters=batch)
            except ClientError:
                continue
            clusters.extend(resp.get("clusters", []))

        for cluster in clusters:
            cluster_arn = cluster["clusterArn"]
            result.nodes.append(
                f.node(
                    cluster_arn,
                    "ecs-cluster",
                    name_from({}, cluster.get("clusterName"), cluster_arn),
                    arn=cluster_arn,
                    state=(cluster.get("status") or "").lower(),
                    properties=json_safe(cluster),
                )
            )

            service_arns: list[str] = []
            for page in ecs.get_paginator("list_services").paginate(cluster=cluster_arn):
                service_arns.extend(page.get("serviceArns", []))

            for start in range(0, len(service_arns), 10):
                batch = service_arns[start : start + 10]
                try:
                    resp = ecs.describe_services(cluster=cluster_arn, services=batch)
                except ClientError:
                    continue
                for svc in resp.get("services", []):
                    service_arn = svc["serviceArn"]
                    result.nodes.append(
                        f.node(
                            service_arn,
                            "ecs-service",
                            name_from({}, svc.get("serviceName"), service_arn),
                            arn=service_arn,
                            state=(svc.get("status") or "").lower(),
                            properties=json_safe(svc),
                        )
                    )
                    result.edges.append(f.edge(cluster_arn, RelationType.CONTAINS, service_arn))
                    awsvpc = (svc.get("networkConfiguration") or {}).get(
                        "awsvpcConfiguration"
                    ) or {}
                    for subnet_id in awsvpc.get("subnets", []):
                        result.edges.append(
                            f.edge(
                                service_arn,
                                RelationType.IN_SUBNET,
                                arn_for_subnet(region, account_id, subnet_id),
                            )
                        )
                    for sg_id in awsvpc.get("securityGroups", []):
                        result.edges.append(
                            f.edge(
                                service_arn,
                                RelationType.SECURED_BY,
                                arn_for_security_group(region, account_id, sg_id),
                            )
                        )
                    if svc.get("taskDefinition"):
                        result.edges.append(
                            f.edge(service_arn, RelationType.USES, svc["taskDefinition"])
                        )
                    for lb in svc.get("loadBalancers", []):
                        if lb.get("targetGroupArn"):
                            result.edges.append(
                                f.edge(
                                    service_arn,
                                    RelationType.TARGETS,
                                    lb["targetGroupArn"],
                                )
                            )

        return result
