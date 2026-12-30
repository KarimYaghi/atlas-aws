"""App Runner collector.

APIs called:  ListServices, DescribeService
Nodes:        apprunner-service
Edges:        service→USES_ROLE (InstanceConfiguration.InstanceRoleArn) when present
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
from atlas.core.schema import RelationType, json_safe, name_from


@register_collector
class AppRunnerCollector(Collector):
    service = "apprunner"
    regional = True

    def collect(
        self, session: boto3.Session, account_id: str, region: str, ctx: CollectionContext
    ) -> CollectionResult:
        apprunner = client_for(session, "apprunner")
        f = ResourceFactory("apprunner", account_id, region, ctx)
        result = CollectionResult()

        for page in apprunner.get_paginator("list_services").paginate():
            for summary in page.get("ServiceSummaryList", []):
                service_arn = summary["ServiceArn"]
                try:
                    svc = apprunner.describe_service(ServiceArn=service_arn)["Service"]
                except ClientError:
                    continue
                result.nodes.append(
                    f.node(
                        service_arn,
                        "apprunner-service",
                        name_from({}, svc.get("ServiceName"), service_arn),
                        arn=service_arn,
                        state=(svc.get("Status") or "").lower(),
                        properties=json_safe(svc),
                    )
                )
                role_arn = (svc.get("InstanceConfiguration") or {}).get("InstanceRoleArn")
                if role_arn:
                    result.edges.append(f.edge(service_arn, RelationType.USES_ROLE, role_arn))

        return result
