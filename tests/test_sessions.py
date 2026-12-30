from pathlib import Path

import boto3
import pytest

from atlas.aws.errors import RoleAssumptionError
from atlas.aws.sessions import BOTO_CONFIG, SessionFactory, client_for
from atlas.core.registry import Account

ACCOUNT = Account(
    alias="acme",
    account_id="123456789012",
    role_arn="arn:aws:iam::123456789012:role/AtlasReadOnlyRole",
    regions=["us-east-1"],
)


def test_assume_role_and_cache(moto_aws: None) -> None:
    factory = SessionFactory(external_id="test-external-id")
    session = factory.get_session(ACCOUNT, "us-east-1")
    assert isinstance(session, boto3.Session)
    assert session.region_name == "us-east-1"
    # Temporary credentials, not the ambient test creds.
    creds = session.get_credentials()
    assert creds is not None and creds.token is not None

    # Second call served from the credential cache (same access key).
    session2 = factory.get_session(ACCOUNT, "eu-west-1")
    assert session2.get_credentials().access_key == creds.access_key
    assert session2.region_name == "eu-west-1"


def test_boto_config_marks_atlas_calls() -> None:
    assert BOTO_CONFIG.user_agent_extra == "atlas/0.1"
    assert BOTO_CONFIG.retries["mode"] == "adaptive"


def test_client_for_uses_config(moto_aws: None) -> None:
    factory = SessionFactory(external_id="test-external-id")
    session = factory.get_session(ACCOUNT, "us-east-1")
    ec2 = client_for(session, "ec2")
    assert "atlas/0.1" in ec2.meta.config.user_agent_extra


def test_account_profile_builds_base_session_from_named_profile(
    moto_aws: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    creds_file = tmp_path / "credentials"
    creds_file.write_text(
        "[clientb-ops]\n"
        "aws_access_key_id = testing-profile\n"
        "aws_secret_access_key = testing-profile\n"
    )
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", str(creds_file))

    account = ACCOUNT.model_copy(update={"alias": "clientb", "profile": "clientb-ops"})
    factory = SessionFactory(external_id="test-external-id")
    session = factory.get_session(account, "us-east-1")
    creds = session.get_credentials()
    assert creds is not None and creds.token is not None  # assumed-role temp creds


def test_unknown_profile_raises_role_assumption_error(
    moto_aws: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # point at an empty credentials file so the profile genuinely doesn't exist
    creds_file = tmp_path / "credentials"
    creds_file.write_text("")
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", str(creds_file))

    account = ACCOUNT.model_copy(update={"alias": "ghost", "profile": "does-not-exist"})
    factory = SessionFactory(external_id="test-external-id")
    with pytest.raises(RoleAssumptionError, match="does-not-exist"):
        factory.get_session(account, "us-east-1")
