"""Kinesis collector.

APIs called:  ListStreams, DescribeStreamSummary
Nodes:        kinesis-stream
Edges:        kinesis-stream→ENCRYPTED_BY kms key (when a CMK ARN is configured)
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
class KinesisCollector(Collector):
    service = "kinesis"
    regional = True

    def collect(
        self, session: boto3.Session, account_id: str, region: str, ctx: CollectionContext
    ) -> CollectionResult:
        kinesis = client_for(session, "kinesis")
        f = ResourceFactory("kinesis", account_id, region, ctx)
        result = CollectionResult()

        for page in kinesis.get_paginator("list_streams").paginate():
            for stream_name in page.get("StreamNames", []):
                try:
                    summary = kinesis.describe_stream_summary(StreamName=stream_name).get(
                        "StreamDescriptionSummary", {}
                    )
                except ClientError:
                    continue

                stream_arn = summary.get("StreamARN")
                if not stream_arn:
                    continue

                result.nodes.append(
                    f.node(
                        stream_arn,
                        "kinesis-stream",
                        stream_name,
                        arn=stream_arn,
                        state=(summary.get("StreamStatus") or "").lower(),
                        properties=json_safe(summary),
                    )
                )

                key_id = summary.get("KeyId")
                if key_id and key_id.startswith("arn:"):
                    result.edges.append(
                        f.edge(stream_arn, RelationType.ENCRYPTED_BY, key_id)
                    )

        return result
