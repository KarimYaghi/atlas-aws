"""EFS collector.

APIs called:  DescribeFileSystems, DescribeMountTargets,
              DescribeMountTargetSecurityGroups
Nodes:        efs-file-system, efs-mount-target
Edges:        file-system→CONTAINS mount-target; mount-target→IN_SUBNET (SubnetId);
              mount-target→SECURED_BY sg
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
class EfsCollector(Collector):
    service = "efs"
    regional = True

    def collect(
        self, session: boto3.Session, account_id: str, region: str, ctx: CollectionContext
    ) -> CollectionResult:
        efs = client_for(session, "efs")
        f = ResourceFactory("efs", account_id, region, ctx)
        result = CollectionResult()

        for page in efs.get_paginator("describe_file_systems").paginate():
            for fs in page["FileSystems"]:
                fs_arn = fs["FileSystemArn"]
                tags = normalize_tags(fs.get("Tags"))
                result.nodes.append(
                    f.node(
                        fs_arn,
                        "efs-file-system",
                        name_from(tags, fs.get("Name"), fs.get("FileSystemId")),
                        arn=fs_arn,
                        state=(fs.get("LifeCycleState") or "").lower(),
                        tags=tags,
                        properties=json_safe(fs),
                    )
                )

                try:
                    mount_targets = efs.describe_mount_targets(FileSystemId=fs["FileSystemId"]).get(
                        "MountTargets", []
                    )
                except ClientError:
                    continue

                for mt in mount_targets:
                    mt_arn = arn_for(
                        "elasticfilesystem",
                        region,
                        account_id,
                        "mount-target/" + mt["MountTargetId"],
                    )
                    result.nodes.append(
                        f.node(
                            mt_arn,
                            "efs-mount-target",
                            name_from({}, mt.get("MountTargetId")),
                            arn=mt_arn,
                            state=(mt.get("LifeCycleState") or "").lower(),
                            properties=json_safe(mt),
                        )
                    )
                    result.edges.append(f.edge(fs_arn, RelationType.CONTAINS, mt_arn))
                    if mt.get("SubnetId"):
                        result.edges.append(
                            f.edge(
                                mt_arn,
                                RelationType.IN_SUBNET,
                                arn_for_subnet(region, account_id, mt["SubnetId"]),
                            )
                        )

                    try:
                        sg_ids = efs.describe_mount_target_security_groups(
                            MountTargetId=mt["MountTargetId"]
                        ).get("SecurityGroups", [])
                    except ClientError:
                        continue
                    for sg_id in sg_ids:
                        result.edges.append(
                            f.edge(
                                mt_arn,
                                RelationType.SECURED_BY,
                                arn_for_security_group(region, account_id, sg_id),
                            )
                        )

        return result
