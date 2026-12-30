"""SNS collector.

APIs called:  ListTopics, GetTopicAttributes, ListSubscriptionsByTopic
Nodes:        sns-topic
Edges:        sns-topic→ENCRYPTED_BY kms key (when a CMK ARN is configured),
              sns-topic→PUBLISHES_TO sqs queue (per sqs-protocol subscription)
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
class SnsCollector(Collector):
    service = "sns"
    regional = True

    def collect(
        self, session: boto3.Session, account_id: str, region: str, ctx: CollectionContext
    ) -> CollectionResult:
        sns = client_for(session, "sns")
        f = ResourceFactory("sns", account_id, region, ctx)
        result = CollectionResult()

        for page in sns.get_paginator("list_topics").paginate():
            for topic in page.get("Topics", []):
                topic_arn = topic.get("TopicArn")
                if not topic_arn:
                    continue

                try:
                    attrs = sns.get_topic_attributes(TopicArn=topic_arn).get("Attributes", {})
                except ClientError:
                    attrs = {}

                result.nodes.append(
                    f.node(
                        topic_arn,
                        "sns-topic",
                        topic_arn.split(":")[-1],
                        arn=topic_arn,
                        properties=json_safe(attrs),
                    )
                )

                kms_key = attrs.get("KmsMasterKeyId")
                if kms_key and kms_key.startswith("arn:"):
                    result.edges.append(
                        f.edge(topic_arn, RelationType.ENCRYPTED_BY, kms_key)
                    )

                try:
                    subs_pages = sns.get_paginator("list_subscriptions_by_topic").paginate(
                        TopicArn=topic_arn
                    )
                    subscriptions = [
                        sub for sub_page in subs_pages for sub in sub_page.get("Subscriptions", [])
                    ]
                except ClientError:
                    subscriptions = []

                for sub in subscriptions:
                    if sub.get("Protocol") == "sqs" and sub.get("Endpoint"):
                        result.edges.append(
                            f.edge(topic_arn, RelationType.PUBLISHES_TO, sub["Endpoint"])
                        )

        return result
