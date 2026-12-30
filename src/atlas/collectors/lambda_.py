"""Lambda collector.

APIs called:  ListFunctions, ListTags, ListEventSourceMappings
Nodes:        function
Edges:        function→USES_ROLE role; if VPC-attached: function→IN_SUBNET
              (per subnet), function→SECURED_BY (per sg)

Note: GetFunction is never called — it returns a code download URL and is
hard-denied by the readonly role (spec 6.2). ListFunctions configuration
data is sufficient.
"""

import contextlib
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
class LambdaCollector(Collector):
    service = "lambda"
    regional = True

    def collect(
        self, session: boto3.Session, account_id: str, region: str, ctx: CollectionContext
    ) -> CollectionResult:
        lam = client_for(session, "lambda")
        f = ResourceFactory("lambda", account_id, region, ctx)
        result = CollectionResult()

        mappings_by_fn: dict[str, list[dict[str, Any]]] = {}
        for page in lam.get_paginator("list_event_source_mappings").paginate():
            for mapping in page["EventSourceMappings"]:
                fn_arn = mapping.get("FunctionArn", "")
                mappings_by_fn.setdefault(fn_arn, []).append(mapping)

        for page in lam.get_paginator("list_functions").paginate():
            for fn in page["Functions"]:
                fn_arn = fn["FunctionArn"]
                tags: dict[str, str] = {}
                # tags are best-effort; the function config is the point
                with contextlib.suppress(ClientError):
                    tags = lam.list_tags(Resource=fn_arn).get("Tags", {})
                properties = json_safe(fn)
                properties["EventSourceMappings"] = json_safe(
                    mappings_by_fn.get(fn_arn, [])
                )
                result.nodes.append(
                    f.node(
                        fn_arn,
                        "function",
                        name_from(tags, fn.get("FunctionName")),
                        arn=fn_arn,
                        state=(fn.get("State") or "").lower(),
                        tags=tags,
                        properties=properties,
                    )
                )
                if fn.get("Role"):
                    result.edges.append(f.edge(fn_arn, RelationType.USES_ROLE, fn["Role"]))
                vpc_config = fn.get("VpcConfig") or {}
                for subnet_id in vpc_config.get("SubnetIds", []):
                    result.edges.append(
                        f.edge(
                            fn_arn,
                            RelationType.IN_SUBNET,
                            arn_for_subnet(region, account_id, subnet_id),
                        )
                    )
                for sg_id in vpc_config.get("SecurityGroupIds", []):
                    result.edges.append(
                        f.edge(
                            fn_arn,
                            RelationType.SECURED_BY,
                            arn_for_security_group(region, account_id, sg_id),
                        )
                    )

        return result
