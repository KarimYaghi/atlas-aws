"""Elastic Beanstalk collector.

APIs called:  DescribeApplications, DescribeEnvironments
Nodes:        beanstalk-application, beanstalk-environment
Edges:        application→CONTAINS environment (matched on ApplicationName)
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
from atlas.core.schema import RelationType, arn_for, json_safe, name_from


@register_collector
class BeanstalkCollector(Collector):
    service = "elasticbeanstalk"
    regional = True

    def collect(
        self, session: boto3.Session, account_id: str, region: str, ctx: CollectionContext
    ) -> CollectionResult:
        eb = client_for(session, "elasticbeanstalk")
        f = ResourceFactory("elasticbeanstalk", account_id, region, ctx)
        result = CollectionResult()

        app_id_by_name: dict[str, str] = {}
        for app in eb.describe_applications().get("Applications", []):
            app_name = app.get("ApplicationName", "")
            app_arn = app.get("ApplicationArn") or arn_for(
                "elasticbeanstalk", region, account_id, "application/" + app_name
            )
            app_id_by_name[app_name] = app_arn
            result.nodes.append(
                f.node(
                    app_arn,
                    "beanstalk-application",
                    name_from({}, app_name, app_arn),
                    arn=app_arn,
                    properties=json_safe(app),
                )
            )

        for page in eb.get_paginator("describe_environments").paginate():
            for env in page.get("Environments", []):
                app_name = env.get("ApplicationName", "")
                env_name = env.get("EnvironmentName", "")
                env_arn = env.get("EnvironmentArn") or arn_for(
                    "elasticbeanstalk",
                    region,
                    account_id,
                    "environment/" + app_name + "/" + env_name,
                )
                result.nodes.append(
                    f.node(
                        env_arn,
                        "beanstalk-environment",
                        name_from({}, env_name, env_arn),
                        arn=env_arn,
                        state=(env.get("Status") or "").lower(),
                        properties=json_safe(env),
                    )
                )
                app_arn = app_id_by_name.get(app_name) or arn_for(
                    "elasticbeanstalk", region, account_id, "application/" + app_name
                )
                result.edges.append(f.edge(app_arn, RelationType.CONTAINS, env_arn))

        return result
