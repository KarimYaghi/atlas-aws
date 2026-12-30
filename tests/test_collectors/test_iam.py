import boto3

from atlas.collectors.base import CollectionContext
from atlas.collectors.iam import IamCollector
from atlas.core.schema import RelationType
from tests.test_collectors.conftest import ACCOUNT_ID, assert_edge, nodes_of_type

ASSUME_ROLE_DOC = (
    '{"Version": "2012-10-17", "Statement": [{"Effect": "Allow", '
    '"Principal": {"Service": "ec2.amazonaws.com"}, "Action": "sts:AssumeRole"}]}'
)


def test_iam_collector_least_data(aws: boto3.Session, ctx: CollectionContext) -> None:
    iam = aws.client("iam")
    role_arn = iam.create_role(RoleName="web-role", AssumeRolePolicyDocument=ASSUME_ROLE_DOC)[
        "Role"
    ]["Arn"]
    policy_arn = iam.create_policy(
        PolicyName="web-policy",
        PolicyDocument=(
            '{"Version": "2012-10-17", "Statement": [{"Effect": "Allow", '
            '"Action": "s3:ListAllMyBuckets", "Resource": "*"}]}'
        ),
    )["Policy"]["Arn"]
    iam.attach_role_policy(RoleName="web-role", PolicyArn=policy_arn)

    profile_arn = iam.create_instance_profile(InstanceProfileName="web-profile")[
        "InstanceProfile"
    ]["Arn"]
    iam.add_role_to_instance_profile(InstanceProfileName="web-profile", RoleName="web-role")

    result = IamCollector().collect(aws, ACCOUNT_ID, "global", ctx)
    assert not result.errors

    roles = {n.id: n for n in nodes_of_type(result, "role")}
    role = roles[role_arn]
    assert role.region == "global"
    # names/ARNs only — never policy documents (spec 7.3)
    assert "AssumeRolePolicyDocument" not in role.properties
    attached = role.properties["AttachedPolicies"]
    assert attached == [{"PolicyName": "web-policy", "PolicyArn": policy_arn}]
    # full-collection expansion: the extracted Allow resource patterns are kept
    # (this policy is Resource:"*", so it lands in wildcard_access, not patterns)
    assert role.properties["wildcard_access"] is True
    assert role.properties["access_patterns"] == []

    profiles = {n.id: n for n in nodes_of_type(result, "instance-profile")}
    profile = profiles[profile_arn]
    assert all("AssumeRolePolicyDocument" not in r for r in profile.properties["Roles"])

    assert_edge(result, profile_arn, RelationType.CONTAINS, role_arn)
