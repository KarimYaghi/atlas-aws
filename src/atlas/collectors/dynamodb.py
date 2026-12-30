"""DynamoDB collector.

APIs called:  ListTables, DescribeTable
Nodes:        dynamodb-table
Edges:        dynamodb-table→ENCRYPTED_BY kms key (SSEDescription.KMSMasterKeyArn)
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
class DynamoDbCollector(Collector):
    service = "dynamodb"
    regional = True

    def collect(
        self, session: boto3.Session, account_id: str, region: str, ctx: CollectionContext
    ) -> CollectionResult:
        ddb = client_for(session, "dynamodb")
        f = ResourceFactory("dynamodb", account_id, region, ctx)
        result = CollectionResult()

        for page in ddb.get_paginator("list_tables").paginate():
            for table_name in page.get("TableNames", []):
                try:
                    table = ddb.describe_table(TableName=table_name)["Table"]
                except ClientError:
                    continue
                table_arn = table["TableArn"]
                result.nodes.append(
                    f.node(
                        table_arn,
                        "dynamodb-table",
                        name_from({}, table.get("TableName")),
                        arn=table_arn,
                        state=(table.get("TableStatus") or "").lower(),
                        properties=json_safe(table),
                    )
                )
                kms_arn = (table.get("SSEDescription") or {}).get("KMSMasterKeyArn")
                if kms_arn:
                    result.edges.append(f.edge(table_arn, RelationType.ENCRYPTED_BY, kms_arn))

        return result
