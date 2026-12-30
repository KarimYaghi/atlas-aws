import io
import zipfile

import boto3

from atlas.collectors.base import CollectionContext
from atlas.collectors.lambda_ import LambdaCollector
from atlas.core.schema import RelationType, arn_for_security_group, arn_for_subnet
from tests.test_collectors.conftest import ACCOUNT_ID, REGION, assert_edge, nodes_of_type


def _zip_bytes() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("handler.py", "def handler(event, context):\n    return 'ok'\n")
    return buf.getvalue()


def test_lambda_collector(aws: boto3.Session, ctx: CollectionContext) -> None:
    ec2 = aws.client("ec2")
    iam = aws.client("iam")
    lam = aws.client("lambda")

    vpc_id = ec2.create_vpc(CidrBlock="10.0.0.0/16")["Vpc"]["VpcId"]
    subnet_id = ec2.create_subnet(VpcId=vpc_id, CidrBlock="10.0.1.0/24")["Subnet"]["SubnetId"]
    sg_id = ec2.create_security_group(GroupName="fn", Description="fn", VpcId=vpc_id)["GroupId"]

    role_arn = iam.create_role(
        RoleName="fn-role",
        AssumeRolePolicyDocument='{"Version": "2012-10-17", "Statement": []}',
    )["Role"]["Arn"]

    fn_arn = lam.create_function(
        FunctionName="worker",
        Runtime="python3.12",
        Role=role_arn,
        Handler="handler.handler",
        Code={"ZipFile": _zip_bytes()},
        VpcConfig={"SubnetIds": [subnet_id], "SecurityGroupIds": [sg_id]},
        Tags={"env": "prod"},
    )["FunctionArn"]
    # list_functions returns the unqualified ARN
    fn_arn = fn_arn.removesuffix(":$LATEST")

    result = LambdaCollector().collect(aws, ACCOUNT_ID, REGION, ctx)
    assert not result.errors

    fns = nodes_of_type(result, "function")
    assert len(fns) == 1
    assert fns[0].id == fn_arn
    assert fns[0].tags == {"env": "prod"}

    assert_edge(result, fn_arn, RelationType.USES_ROLE, role_arn)
    assert_edge(result, fn_arn, RelationType.IN_SUBNET,
                arn_for_subnet(REGION, ACCOUNT_ID, subnet_id))
    assert_edge(result, fn_arn, RelationType.SECURED_BY,
                arn_for_security_group(REGION, ACCOUNT_ID, sg_id))
