"""API Gateway collector.

APIs called:  GetRestApis (apigateway, REST/v1),
              GetApis (apigatewayv2, HTTP + WebSocket)
Nodes:        api-gateway-rest, api-gateway-http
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
from atlas.core.schema import arn_for, json_safe


@register_collector
class ApiGatewayCollector(Collector):
    service = "apigateway"
    regional = True

    def collect(
        self, session: boto3.Session, account_id: str, region: str, ctx: CollectionContext
    ) -> CollectionResult:
        rest = client_for(session, "apigateway")
        http = client_for(session, "apigatewayv2")
        f = ResourceFactory("apigateway", account_id, region, ctx)
        result = CollectionResult()

        # --- REST / v1 APIs ---
        for page in rest.get_paginator("get_rest_apis").paginate():
            for item in page.get("items", []):
                api_arn = arn_for("apigateway", region, account_id, "/restapis/" + item["id"])
                result.nodes.append(
                    f.node(
                        api_arn,
                        "api-gateway-rest",
                        item.get("name") or item["id"],
                        arn=api_arn,
                        properties=json_safe(item),
                    )
                )

        # --- HTTP / WebSocket (v2) APIs ---
        for api in http.get_apis().get("Items", []):
            api_arn = arn_for("apigateway", region, account_id, "/apis/" + api["ApiId"])
            result.nodes.append(
                f.node(
                    api_arn,
                    "api-gateway-http",
                    api.get("Name") or api["ApiId"],
                    arn=api_arn,
                    properties=json_safe(api),
                )
            )

        return result
