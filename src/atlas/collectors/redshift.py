"""Redshift collector.

APIs called:  DescribeClusterSubnetGroups, DescribeClusters
Nodes:        redshift-cluster
Edges:        cluster→IN_SUBNET (per subnet of its cluster subnet group),
              cluster→SECURED_BY sg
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
    arn_for_security_group,
    arn_for_subnet,
    json_safe,
    name_from,
    normalize_tags,
)


@register_collector
class RedshiftCollector(Collector):
    service = "redshift"
    regional = True

    def collect(
        self, session: boto3.Session, account_id: str, region: str, ctx: CollectionContext
    ) -> CollectionResult:
        rs = client_for(session, "redshift")
        f = ResourceFactory("redshift", account_id, region, ctx)
        result = CollectionResult()

        # --- cluster subnet groups: name → [subnet ids] ---
        subnets_by_group: dict[str, list[str]] = {}
        for page in rs.get_paginator("describe_cluster_subnet_groups").paginate():
            for group in page["ClusterSubnetGroups"]:
                subnets_by_group[group["ClusterSubnetGroupName"]] = [
                    s["SubnetIdentifier"]
                    for s in group.get("Subnets", [])
                    if s.get("SubnetIdentifier")
                ]

        # --- clusters ---
        for page in rs.get_paginator("describe_clusters").paginate():
            for c in page["Clusters"]:
                c_arn = c.get("ClusterNamespaceArn") or arn_for(
                    "redshift", region, account_id, "cluster:" + c["ClusterIdentifier"]
                )
                tags = normalize_tags(c.get("Tags"))
                result.nodes.append(
                    f.node(
                        c_arn,
                        "redshift-cluster",
                        name_from(tags, c.get("ClusterIdentifier")),
                        arn=c_arn,
                        state=(c.get("ClusterStatus") or "").lower(),
                        tags=tags,
                        properties=json_safe(c),
                    )
                )
                for subnet_id in subnets_by_group.get(c.get("ClusterSubnetGroupName", ""), []):
                    result.edges.append(
                        f.edge(
                            c_arn,
                            RelationType.IN_SUBNET,
                            arn_for_subnet(region, account_id, subnet_id),
                        )
                    )
                for sg in c.get("VpcSecurityGroups", []):
                    if sg.get("VpcSecurityGroupId"):
                        result.edges.append(
                            f.edge(
                                c_arn,
                                RelationType.SECURED_BY,
                                arn_for_security_group(
                                    region, account_id, sg["VpcSecurityGroupId"]
                                ),
                            )
                        )

        return result
