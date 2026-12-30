"""CLI end-to-end THROUGH the entrypoint (Typer runner), production DB path.

Regression coverage for the event-loop bug: each CLI command is its own
asyncio.run() → its own event loop. The engine must be created and disposed
inside that loop and never cached at module level across loops (asyncpg:
"Future attached to a different loop" / "Event loop is closed"). These tests
deliberately do NOT inject a session factory — the CLI resolves the DB from
ATLAS_DATABASE_URL exactly as in production.
"""

import asyncio
import re
from collections.abc import Iterator
from pathlib import Path

import boto3
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import create_async_engine
from typer.testing import CliRunner

from atlas.cli import app
from atlas.config import get_settings
from atlas.core.schema import arn_for_instance
from atlas.db import engine as engine_module
from atlas.db.models import AccountRow, Base

runner = CliRunner()
REGION = "us-east-1"
ACCOUNT_ID = "123456789012"


def flat(output: str) -> str:
    """Strip rich table borders/whitespace so wrapped cell values match."""
    return re.sub(r"[│┃\s]", "", output)


@pytest.fixture
def cli_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """File-backed test DB via env var — the CLI's production configuration
    path. Ensures no session factory is injected and no engine survives."""
    url = f"sqlite+aiosqlite:///{tmp_path}/atlas.db"
    monkeypatch.setenv("ATLAS_DATABASE_URL", url)
    get_settings.cache_clear()

    saved_factory, saved_engine = engine_module._session_factory, engine_module._engine
    engine_module._session_factory = None
    engine_module._engine = None

    async def create_schema() -> None:
        engine = create_async_engine(url)
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        await engine.dispose()

    asyncio.run(create_schema())
    yield url
    engine_module._session_factory, engine_module._engine = saved_factory, saved_engine
    get_settings.cache_clear()


def _assert_no_cached_engine() -> None:
    """The event-loop contract: a CLI command must not leave an engine (bound
    to its now-closed loop) in the module cache for the next command."""
    assert engine_module._engine is None
    assert engine_module._session_factory is None


def _build_stack() -> str:
    """A small real-ish stack: instance in subnet+SG, in an ASG, volume, role."""
    ec2 = boto3.client("ec2", region_name=REGION)
    iam = boto3.client("iam", region_name=REGION)
    autoscaling = boto3.client("autoscaling", region_name=REGION)

    vpc_id = ec2.create_vpc(CidrBlock="10.0.0.0/16")["Vpc"]["VpcId"]
    subnet_id = ec2.create_subnet(
        VpcId=vpc_id, CidrBlock="10.0.1.0/24", AvailabilityZone=f"{REGION}a"
    )["Subnet"]["SubnetId"]
    sg_id = ec2.create_security_group(GroupName="app", Description="app", VpcId=vpc_id)[
        "GroupId"
    ]
    iam.create_role(
        RoleName="app-role",
        AssumeRolePolicyDocument='{"Version": "2012-10-17", "Statement": []}',
    )

    ami_id = ec2.describe_images(Owners=["amazon"])["Images"][0]["ImageId"]
    ec2.create_launch_template(
        LaunchTemplateName="app-lt",
        LaunchTemplateData={
            "ImageId": ami_id,
            "InstanceType": "t3.micro",
            "SecurityGroupIds": [sg_id],
        },
    )
    autoscaling.create_auto_scaling_group(
        AutoScalingGroupName="app-asg",
        LaunchTemplate={"LaunchTemplateName": "app-lt", "Version": "$Latest"},
        MinSize=1,
        MaxSize=1,
        DesiredCapacity=1,
        VPCZoneIdentifier=subnet_id,
    )
    instance_id = autoscaling.describe_auto_scaling_groups(
        AutoScalingGroupNames=["app-asg"]
    )["AutoScalingGroups"][0]["Instances"][0]["InstanceId"]

    volume_id = ec2.create_volume(AvailabilityZone=f"{REGION}a", Size=8)["VolumeId"]
    ec2.attach_volume(VolumeId=volume_id, InstanceId=instance_id, Device="/dev/sdf")
    return instance_id


def test_cli_full_flow_one_loop_per_command(cli_env: str, moto_aws: None) -> None:
    """account add → list → collect → ls → show → summary, each command in its
    own event loop against the same production-path DB. `collect` in
    particular runs the collection AND the follow-up run report in one loop
    (the original bug called asyncio.run twice)."""
    result = runner.invoke(app, [
        "account", "add", "--alias", "acme", "--account-id", ACCOUNT_ID,
        "--role-arn", f"arn:aws:iam::{ACCOUNT_ID}:role/AtlasReadOnlyRole",
        "--regions", REGION, "--client-name", "ACME",
    ])
    assert result.exit_code == 0, result.output
    assert "registered" in result.output
    _assert_no_cached_engine()

    result = runner.invoke(app, ["account", "list"])
    assert result.exit_code == 0, result.output
    assert "acme" in result.output and "never" in result.output
    _assert_no_cached_engine()

    instance_id = _build_stack()

    result = runner.invoke(app, ["collect", "acme"])
    assert result.exit_code == 0, result.output
    # "partial" is legitimate now that ~36 collectors run: moto does not back
    # every service (bedrock, global accelerator, organizations…) so some
    # collectors soft-fail. The run must still complete and store the graph.
    assert "success" in result.output or "partial" in result.output
    _assert_no_cached_engine()

    result = runner.invoke(app, ["ls", "acme", "--service", "ec2", "--type", "instance"])
    assert result.exit_code == 0, result.output
    assert instance_id in flat(result.output)

    instance_arn = arn_for_instance(REGION, ACCOUNT_ID, instance_id)
    result = runner.invoke(app, ["show", "acme", instance_arn])
    assert result.exit_code == 0, result.output
    assert "IN_SUBNET" in result.output
    assert "SECURED_BY" in result.output
    assert "MEMBER_OF" in result.output and "app-asg" in result.output
    assert "ATTACHED_TO" in result.output  # inbound: volume attached to instance

    result = runner.invoke(app, ["summary", "acme"])
    assert result.exit_code == 0, result.output
    assert "ec2:instance" in result.output
    _assert_no_cached_engine()


def test_cli_account_add_profile_round_trip(cli_env: str) -> None:
    result = runner.invoke(app, [
        "account", "add", "--alias", "clientb", "--account-id", ACCOUNT_ID,
        "--role-arn", f"arn:aws:iam::{ACCOUNT_ID}:role/AtlasReadOnlyRole",
        "--regions", REGION, "--profile", "clientb-ops",
    ])
    assert result.exit_code == 0, result.output

    async def fetch_profile() -> str | None:
        engine = create_async_engine(cli_env)
        try:
            async with engine.connect() as conn:
                return await conn.scalar(
                    select(AccountRow.profile).where(AccountRow.alias == "clientb")
                )
        finally:
            await engine.dispose()

    assert asyncio.run(fetch_profile()) == "clientb-ops"
