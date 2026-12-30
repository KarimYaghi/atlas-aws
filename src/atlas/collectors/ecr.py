"""ECR collector.

APIs called:  DescribeRepositories
Nodes:        ecr-repository
Edges:        none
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
from atlas.core.schema import json_safe, name_from


@register_collector
class EcrCollector(Collector):
    service = "ecr"
    regional = True

    def collect(
        self, session: boto3.Session, account_id: str, region: str, ctx: CollectionContext
    ) -> CollectionResult:
        ecr = client_for(session, "ecr")
        f = ResourceFactory("ecr", account_id, region, ctx)
        result = CollectionResult()

        for page in ecr.get_paginator("describe_repositories").paginate():
            for repo in page.get("repositories", []):
                repo_arn = repo["repositoryArn"]
                result.nodes.append(
                    f.node(
                        repo_arn,
                        "ecr-repository",
                        name_from({}, repo.get("repositoryName"), repo_arn),
                        arn=repo_arn,
                        properties=json_safe(repo),
                    )
                )

        return result
