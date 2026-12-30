"""RDS collector.

APIs called:  DescribeDBInstances, DescribeDBClusters, DescribeDBSubnetGroups,
              DescribeDBSnapshots, DescribeDBClusterSnapshots
Nodes:        db-instance, db-cluster, db-subnet-group, db-snapshot,
              db-cluster-snapshot
Edges:        db-instance→IN_SUBNET (one edge per subnet in its subnet group),
              db-instance→SECURED_BY sg, cluster→CONTAINS db-instance,
              db-snapshot→SNAPSHOT_OF db-instance,
              db-cluster-snapshot→SNAPSHOT_OF db-cluster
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
    arn_for_db_cluster,
    arn_for_db_instance,
    arn_for_security_group,
    arn_for_subnet,
    json_safe,
    name_from,
    normalize_tags,
)


@register_collector
class RdsCollector(Collector):
    service = "rds"
    regional = True

    def collect(
        self, session: boto3.Session, account_id: str, region: str, ctx: CollectionContext
    ) -> CollectionResult:
        rds = client_for(session, "rds")
        f = ResourceFactory("rds", account_id, region, ctx)
        result = CollectionResult()

        # --- subnet groups ---
        for page in rds.get_paginator("describe_db_subnet_groups").paginate():
            for sng in page["DBSubnetGroups"]:
                sng_arn = sng.get("DBSubnetGroupArn") or (
                    f"arn:aws:rds:{region}:{account_id}:subgrp:{sng['DBSubnetGroupName']}"
                )
                result.nodes.append(
                    f.node(
                        sng_arn,
                        "db-subnet-group",
                        sng["DBSubnetGroupName"],
                        arn=sng_arn,
                        state=(sng.get("SubnetGroupStatus") or "").lower(),
                        properties=json_safe(sng),
                    )
                )

        # --- clusters ---
        for page in rds.get_paginator("describe_db_clusters").paginate():
            for cluster in page["DBClusters"]:
                cluster_arn = cluster["DBClusterArn"]
                tags = normalize_tags(cluster.get("TagList"))
                result.nodes.append(
                    f.node(
                        cluster_arn,
                        "db-cluster",
                        name_from(tags, cluster.get("DBClusterIdentifier")),
                        arn=cluster_arn,
                        state=(cluster.get("Status") or "").lower(),
                        tags=tags,
                        properties=json_safe(cluster),
                    )
                )
                for member in cluster.get("DBClusterMembers", []):
                    if member.get("DBInstanceIdentifier"):
                        result.edges.append(
                            f.edge(
                                cluster_arn,
                                RelationType.CONTAINS,
                                arn_for_db_instance(
                                    region, account_id, member["DBInstanceIdentifier"]
                                ),
                            )
                        )

        # --- instances ---
        for page in rds.get_paginator("describe_db_instances").paginate():
            for db in page["DBInstances"]:
                db_arn = db["DBInstanceArn"]
                tags = normalize_tags(db.get("TagList"))
                result.nodes.append(
                    f.node(
                        db_arn,
                        "db-instance",
                        name_from(tags, db.get("DBInstanceIdentifier")),
                        arn=db_arn,
                        state=(db.get("DBInstanceStatus") or "").lower(),
                        tags=tags,
                        properties=json_safe(db),
                    )
                )
                for subnet in (db.get("DBSubnetGroup") or {}).get("Subnets", []):
                    if subnet.get("SubnetIdentifier"):
                        result.edges.append(
                            f.edge(
                                db_arn,
                                RelationType.IN_SUBNET,
                                arn_for_subnet(region, account_id, subnet["SubnetIdentifier"]),
                            )
                        )
                for sg in db.get("VpcSecurityGroups", []):
                    if sg.get("VpcSecurityGroupId"):
                        result.edges.append(
                            f.edge(
                                db_arn,
                                RelationType.SECURED_BY,
                                arn_for_security_group(
                                    region, account_id, sg["VpcSecurityGroupId"]
                                ),
                            )
                        )

        # --- snapshots ---
        for page in rds.get_paginator("describe_db_snapshots").paginate():
            for snap in page["DBSnapshots"]:
                snap_arn = snap["DBSnapshotArn"]
                tags = normalize_tags(snap.get("TagList"))
                result.nodes.append(
                    f.node(
                        snap_arn,
                        "db-snapshot",
                        name_from(tags, snap.get("DBSnapshotIdentifier")),
                        arn=snap_arn,
                        state=(snap.get("Status") or "").lower(),
                        tags=tags,
                        properties=json_safe(snap),
                    )
                )
                if snap.get("DBInstanceIdentifier"):
                    result.edges.append(
                        f.edge(
                            snap_arn,
                            RelationType.SNAPSHOT_OF,
                            arn_for_db_instance(region, account_id, snap["DBInstanceIdentifier"]),
                        )
                    )

        for page in rds.get_paginator("describe_db_cluster_snapshots").paginate():
            for snap in page["DBClusterSnapshots"]:
                snap_arn = snap["DBClusterSnapshotArn"]
                tags = normalize_tags(snap.get("TagList"))
                result.nodes.append(
                    f.node(
                        snap_arn,
                        "db-cluster-snapshot",
                        name_from(tags, snap.get("DBClusterSnapshotIdentifier")),
                        arn=snap_arn,
                        state=(snap.get("Status") or "").lower(),
                        tags=tags,
                        properties=json_safe(snap),
                    )
                )
                if snap.get("DBClusterIdentifier"):
                    result.edges.append(
                        f.edge(
                            snap_arn,
                            RelationType.SNAPSHOT_OF,
                            arn_for_db_cluster(region, account_id, snap["DBClusterIdentifier"]),
                        )
                    )

        return result
