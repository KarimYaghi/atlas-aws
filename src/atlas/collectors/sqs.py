"""SQS collector.

APIs called:  ListQueues, GetQueueAttributes
Nodes:        sqs-queue
Edges:        sqs-queue→ENCRYPTED_BY kms key (when a CMK ARN is configured)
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
from atlas.core.schema import RelationType, json_safe


@register_collector
class SqsCollector(Collector):
    service = "sqs"
    regional = True

    def collect(
        self, session: boto3.Session, account_id: str, region: str, ctx: CollectionContext
    ) -> CollectionResult:
        sqs = client_for(session, "sqs")
        f = ResourceFactory("sqs", account_id, region, ctx)
        result = CollectionResult()

        for page in sqs.get_paginator("list_queues").paginate():
            for queue_url in page.get("QueueUrls", []):
                try:
                    attrs = sqs.get_queue_attributes(
                        QueueUrl=queue_url, AttributeNames=["All"]
                    ).get("Attributes", {})
                except ClientError:
                    continue

                queue_arn = attrs.get("QueueArn")
                if not queue_arn:
                    continue

                result.nodes.append(
                    f.node(
                        queue_arn,
                        "sqs-queue",
                        queue_arn.split(":")[-1],
                        arn=queue_arn,
                        properties=json_safe(attrs),
                    )
                )

                kms_key = attrs.get("KmsMasterKeyId")
                if kms_key and kms_key.startswith("arn:"):
                    result.edges.append(
                        f.edge(queue_arn, RelationType.ENCRYPTED_BY, kms_key)
                    )

        return result
