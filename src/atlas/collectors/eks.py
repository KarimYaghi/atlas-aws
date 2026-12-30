"""EKS collector.

APIs called:  ListClusters, DescribeCluster, ListNodegroups, DescribeNodegroup,
              ListFargateProfiles, DescribeFargateProfile
Nodes:        eks-cluster, eks-nodegroup, fargate-profile
Edges:        cluster→USES_ROLE role; cluster→IN_SUBNET (per subnet);
              cluster→SECURED_BY (per sg + cluster security group);
              cluster→CONTAINS nodegroup, cluster→CONTAINS fargate-profile;
              nodegroup→USES_ROLE nodeRole, nodegroup→IN_SUBNET (per subnet);
              fargate-profile→USES_ROLE podExecutionRoleArn,
              fargate-profile→IN_SUBNET (per subnet)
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
    arn_for_security_group,
    arn_for_subnet,
    json_safe,
    name_from,
)


@register_collector
class EksCollector(Collector):
    service = "eks"
    regional = True

    def collect(
        self, session: boto3.Session, account_id: str, region: str, ctx: CollectionContext
    ) -> CollectionResult:
        eks = client_for(session, "eks")
        f = ResourceFactory("eks", account_id, region, ctx)
        result = CollectionResult()

        for page in eks.get_paginator("list_clusters").paginate():
            for cluster_name in page.get("clusters", []):
                try:
                    cluster = eks.describe_cluster(name=cluster_name)["cluster"]
                except ClientError:
                    continue
                cluster_arn = cluster["arn"]
                tags = cluster.get("tags") or {}
                result.nodes.append(
                    f.node(
                        cluster_arn,
                        "eks-cluster",
                        name_from(tags, cluster.get("name"), cluster_name),
                        arn=cluster_arn,
                        state=(cluster.get("status") or "").lower(),
                        tags=tags,
                        properties=json_safe(cluster),
                    )
                )
                if cluster.get("roleArn"):
                    result.edges.append(
                        f.edge(cluster_arn, RelationType.USES_ROLE, cluster["roleArn"])
                    )
                vpc_config = cluster.get("resourcesVpcConfig") or {}
                for subnet_id in vpc_config.get("subnetIds", []):
                    result.edges.append(
                        f.edge(
                            cluster_arn,
                            RelationType.IN_SUBNET,
                            arn_for_subnet(region, account_id, subnet_id),
                        )
                    )
                sg_ids = list(vpc_config.get("securityGroupIds", []))
                if vpc_config.get("clusterSecurityGroupId"):
                    sg_ids.append(vpc_config["clusterSecurityGroupId"])
                for sg_id in sg_ids:
                    result.edges.append(
                        f.edge(
                            cluster_arn,
                            RelationType.SECURED_BY,
                            arn_for_security_group(region, account_id, sg_id),
                        )
                    )

                # --- nodegroups ---
                for ng_page in eks.get_paginator("list_nodegroups").paginate(
                    clusterName=cluster_name
                ):
                    for ng_name in ng_page.get("nodegroups", []):
                        try:
                            ng = eks.describe_nodegroup(
                                clusterName=cluster_name, nodegroupName=ng_name
                            )["nodegroup"]
                        except ClientError:
                            continue
                        ng_arn = ng["nodegroupArn"]
                        ng_tags = ng.get("tags") or {}
                        result.nodes.append(
                            f.node(
                                ng_arn,
                                "eks-nodegroup",
                                name_from(ng_tags, ng.get("nodegroupName"), ng_name),
                                arn=ng_arn,
                                state=(ng.get("status") or "").lower(),
                                tags=ng_tags,
                                properties=json_safe(ng),
                            )
                        )
                        result.edges.append(f.edge(cluster_arn, RelationType.CONTAINS, ng_arn))
                        if ng.get("nodeRole"):
                            result.edges.append(
                                f.edge(ng_arn, RelationType.USES_ROLE, ng["nodeRole"])
                            )
                        for subnet_id in ng.get("subnets", []):
                            result.edges.append(
                                f.edge(
                                    ng_arn,
                                    RelationType.IN_SUBNET,
                                    arn_for_subnet(region, account_id, subnet_id),
                                )
                            )

                # --- fargate profiles ---
                for fp_page in eks.get_paginator("list_fargate_profiles").paginate(
                    clusterName=cluster_name
                ):
                    for fp_name in fp_page.get("fargateProfileNames", []):
                        try:
                            fp = eks.describe_fargate_profile(
                                clusterName=cluster_name, fargateProfileName=fp_name
                            )["fargateProfile"]
                        except ClientError:
                            continue
                        fp_arn = fp["fargateProfileArn"]
                        fp_tags = fp.get("tags") or {}
                        result.nodes.append(
                            f.node(
                                fp_arn,
                                "fargate-profile",
                                name_from(fp_tags, fp.get("fargateProfileName"), fp_name),
                                arn=fp_arn,
                                state=(fp.get("status") or "").lower(),
                                tags=fp_tags,
                                properties=json_safe(fp),
                            )
                        )
                        result.edges.append(f.edge(cluster_arn, RelationType.CONTAINS, fp_arn))
                        if fp.get("podExecutionRoleArn"):
                            result.edges.append(
                                f.edge(
                                    fp_arn,
                                    RelationType.USES_ROLE,
                                    fp["podExecutionRoleArn"],
                                )
                            )
                        for subnet_id in fp.get("subnets", []):
                            result.edges.append(
                                f.edge(
                                    fp_arn,
                                    RelationType.IN_SUBNET,
                                    arn_for_subnet(region, account_id, subnet_id),
                                )
                            )

        return result
