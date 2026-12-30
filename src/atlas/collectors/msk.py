"""MSK (Amazon Managed Streaming for Apache Kafka) collector.

APIs called:  ListClustersV2 (fallback ListClusters)
Nodes:        msk-cluster
Edges:        msk-cluster→IN_SUBNET subnet (per broker client subnet),
              msk-cluster→SECURED_BY security-group (per broker security group)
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
    arn_for_security_group,
    arn_for_subnet,
    json_safe,
    name_from,
    normalize_tags,
)


@register_collector
class MskCollector(Collector):
    service = "kafka"
    regional = True

    def collect(
        self, session: boto3.Session, account_id: str, region: str, ctx: CollectionContext
    ) -> CollectionResult:
        kafka = client_for(session, "kafka")
        f = ResourceFactory("kafka", account_id, region, ctx)
        result = CollectionResult()

        clusters: list[dict[str, Any]] = []
        try:
            for page in kafka.get_paginator("list_clusters_v2").paginate():
                clusters.extend(page.get("ClusterInfoList", []))
        except Exception:  # list_clusters_v2 unavailable — fall back to the v1 shape
            for page in kafka.get_paginator("list_clusters").paginate():
                clusters.extend(page.get("ClusterInfoList", []))

        for cluster in clusters:
            cluster_arn = cluster.get("ClusterArn")
            if not cluster_arn:
                continue

            tags = normalize_tags(
                [{"Key": k, "Value": v} for k, v in (cluster.get("Tags") or {}).items()]
            )
            result.nodes.append(
                f.node(
                    cluster_arn,
                    "msk-cluster",
                    name_from(tags, cluster.get("ClusterName")),
                    arn=cluster_arn,
                    state=(cluster.get("State") or "").lower(),
                    tags=tags,
                    properties=json_safe(cluster),
                )
            )

            # Provisioned clusters expose the broker networking; v1 shapes and
            # serverless clusters differ — if absent we simply emit the node.
            broker_info = (cluster.get("Provisioned") or {}).get(
                "BrokerNodeGroupInfo"
            ) or cluster.get("BrokerNodeGroupInfo") or {}

            for subnet_id in broker_info.get("ClientSubnets", []):
                result.edges.append(
                    f.edge(
                        cluster_arn,
                        RelationType.IN_SUBNET,
                        arn_for_subnet(region, account_id, subnet_id),
                    )
                )
            for sg_id in broker_info.get("SecurityGroups", []):
                result.edges.append(
                    f.edge(
                        cluster_arn,
                        RelationType.SECURED_BY,
                        arn_for_security_group(region, account_id, sg_id),
                    )
                )

        return result
