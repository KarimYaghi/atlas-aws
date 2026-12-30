"""ElastiCache collector.

APIs called:  DescribeCacheSubnetGroups, DescribeCacheClusters,
              DescribeReplicationGroups
Nodes:        elasticache-cluster, elasticache-replication-group
Edges:        cluster→IN_SUBNET (per subnet of its cache subnet group),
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
)


@register_collector
class ElastiCacheCollector(Collector):
    service = "elasticache"
    regional = True

    def collect(
        self, session: boto3.Session, account_id: str, region: str, ctx: CollectionContext
    ) -> CollectionResult:
        ec = client_for(session, "elasticache")
        f = ResourceFactory("elasticache", account_id, region, ctx)
        result = CollectionResult()

        # --- cache subnet groups: name → [subnet ids] ---
        subnets_by_group: dict[str, list[str]] = {}
        for page in ec.get_paginator("describe_cache_subnet_groups").paginate():
            for group in page["CacheSubnetGroups"]:
                subnets_by_group[group["CacheSubnetGroupName"]] = [
                    s["SubnetIdentifier"]
                    for s in group.get("Subnets", [])
                    if s.get("SubnetIdentifier")
                ]

        # --- cache clusters ---
        for page in ec.get_paginator("describe_cache_clusters").paginate(ShowCacheNodeInfo=True):
            for cc in page["CacheClusters"]:
                cc_arn = cc.get("ARN") or arn_for(
                    "elasticache", region, account_id, "cluster:" + cc["CacheClusterId"]
                )
                result.nodes.append(
                    f.node(
                        cc_arn,
                        "elasticache-cluster",
                        name_from({}, cc.get("CacheClusterId")),
                        arn=cc_arn,
                        state=(cc.get("CacheClusterStatus") or "").lower(),
                        properties=json_safe(cc),
                    )
                )
                for subnet_id in subnets_by_group.get(cc.get("CacheSubnetGroupName", ""), []):
                    result.edges.append(
                        f.edge(
                            cc_arn,
                            RelationType.IN_SUBNET,
                            arn_for_subnet(region, account_id, subnet_id),
                        )
                    )
                for sg in cc.get("SecurityGroups", []):
                    if sg.get("SecurityGroupId"):
                        result.edges.append(
                            f.edge(
                                cc_arn,
                                RelationType.SECURED_BY,
                                arn_for_security_group(region, account_id, sg["SecurityGroupId"]),
                            )
                        )

        # --- replication groups ---
        for page in ec.get_paginator("describe_replication_groups").paginate():
            for rg in page["ReplicationGroups"]:
                rg_arn = rg.get("ARN") or arn_for(
                    "elasticache",
                    region,
                    account_id,
                    "replicationgroup:" + rg["ReplicationGroupId"],
                )
                result.nodes.append(
                    f.node(
                        rg_arn,
                        "elasticache-replication-group",
                        name_from({}, rg.get("ReplicationGroupId")),
                        arn=rg_arn,
                        state=(rg.get("Status") or "").lower(),
                        properties=json_safe(rg),
                    )
                )

        return result
