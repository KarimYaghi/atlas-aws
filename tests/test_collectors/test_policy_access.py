"""End-to-end proof that IAM policies are collected into CAN_ACCESS edges.

Chains the two halves of the policy-access feature: the IAM collector extracts
each principal's Allow *resource patterns* from real (moto) policies, and the
post-merge pass (analysis/policy_access.py) turns them into CAN_ACCESS edges to
the concrete resource nodes they match. This is exactly what the collection
runner does after every run.
"""

import json

import boto3

from atlas.analysis.policy_access import policy_access_edges
from atlas.collectors.base import CollectionContext
from atlas.collectors.iam import IamCollector
from atlas.core.schema import Node, RelationType, arn_for_s3_bucket
from tests.conftest import NOW
from tests.test_collectors.conftest import ACCOUNT_ID


def _bucket_node(name: str) -> Node:
    arn = arn_for_s3_bucket(name)
    return Node(
        id=arn,
        account_id=ACCOUNT_ID,
        region="us-east-1",
        service="s3",
        resource_type="bucket",
        name=name,
        arn=arn,
        collected_at=NOW,
        collection_id="run-1",
    )


def test_policy_access_collected_end_to_end(aws: boto3.Session, ctx: CollectionContext) -> None:
    iam = aws.client("iam")
    bucket_arn = arn_for_s3_bucket("megacorp-data")
    doc = json.dumps(
        {
            "Version": "2012-10-17",
            "Statement": [
                {"Effect": "Allow", "Action": ["s3:GetObject"], "Resource": f"{bucket_arn}/*"}
            ],
        }
    )
    policy_arn = iam.create_policy(PolicyName="data-read", PolicyDocument=doc)["Policy"]["Arn"]
    iam.create_user(UserName="alice")
    iam.attach_user_policy(UserName="alice", PolicyArn=policy_arn)

    result = IamCollector().collect(aws, ACCOUNT_ID, "global", ctx)
    alice = next(n for n in result.nodes if n.resource_type == "iam-user" and n.name == "alice")
    # the collector extracted the Allow resource pattern from the attached policy
    assert f"{bucket_arn}/*" in alice.properties["access_patterns"]
    assert alice.properties["wildcard_access"] is False

    # the post-merge pass matches it to the concrete bucket node → CAN_ACCESS
    edges = policy_access_edges([*result.nodes, _bucket_node("megacorp-data")], NOW, "run-1")
    assert any(
        e.source_id == alice.id
        and e.relation == RelationType.CAN_ACCESS
        and e.target_id == bucket_arn
        for e in edges
    ), "expected a CAN_ACCESS edge from alice to the bucket her policy allows"


def test_group_policy_inherited_by_user(aws: boto3.Session, ctx: CollectionContext) -> None:
    iam = aws.client("iam")
    bucket_arn = arn_for_s3_bucket("shared-logs")
    doc = json.dumps(
        {
            "Version": "2012-10-17",
            "Statement": [{"Effect": "Allow", "Action": "s3:*", "Resource": bucket_arn}],
        }
    )
    policy_arn = iam.create_policy(PolicyName="logs-rw", PolicyDocument=doc)["Policy"]["Arn"]
    iam.create_group(GroupName="ops")
    iam.attach_group_policy(GroupName="ops", PolicyArn=policy_arn)
    iam.create_user(UserName="bob")
    iam.add_user_to_group(GroupName="ops", UserName="bob")

    result = IamCollector().collect(aws, ACCOUNT_ID, "global", ctx)
    bob = next(n for n in result.nodes if n.resource_type == "iam-user" and n.name == "bob")
    # bob inherits the group's Allow pattern
    assert bucket_arn in bob.properties["access_patterns"]

    edges = policy_access_edges([*result.nodes, _bucket_node("shared-logs")], NOW, "run-1")
    assert any(
        e.source_id == bob.id and e.target_id == bucket_arn for e in edges
    ), "user should inherit CAN_ACCESS from group policy"


def test_wildcard_access_does_not_explode(aws: boto3.Session, ctx: CollectionContext) -> None:
    iam = aws.client("iam")
    doc = '{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Action":"*","Resource":"*"}]}'
    policy_arn = iam.create_policy(PolicyName="admin-all", PolicyDocument=doc)["Policy"]["Arn"]
    iam.create_user(UserName="root-admin")
    iam.attach_user_policy(UserName="root-admin", PolicyArn=policy_arn)

    result = IamCollector().collect(aws, ACCOUNT_ID, "global", ctx)
    admin = next(n for n in result.nodes if n.name == "root-admin")
    assert admin.properties["wildcard_access"] is True
    assert admin.properties["access_patterns"] == []

    # a Resource:"*" admin must NOT get an edge to every node (no n² blow-up)
    edges = policy_access_edges([*result.nodes, _bucket_node("any-bucket")], NOW, "run-1")
    assert not any(
        e.source_id == admin.id and e.relation == RelationType.CAN_ACCESS for e in edges
    )
