"""Plan builder (spec 5.1/5.3/5.4). The core assertion is acceptance #5:
building a plan performs ZERO mutating AWS calls — every method the planner
touches on any client is read-shaped, enforced by a recording fake session."""

from __future__ import annotations

import json
import re
from typing import Any

import pytest
from botocore.exceptions import ClientError

from atlas.core.registry import Account
from atlas.enablement.definitions import DEFINITIONS
from atlas.enablement.planner import (
    PlanningError,
    PrerequisiteNotMetError,
    iam_action_name,
    plan_aws_side,
)

REGION = "us-east-1"
ACCOUNT = Account(
    alias="acme",
    account_id="123456789012",
    role_arn="arn:aws:iam::123456789012:role/AtlasReadOnlyRole",
    enablement_role_arn="arn:aws:iam::123456789012:role/AtlasEnablementRole",
    regions=[REGION],
)

# every API the planner may call must match this — read-only by construction
_READ_ONLY_METHOD = re.compile(r"^(list|get|describe|simulate|batch_get)_")


class RecordingClient:
    def __init__(self, session: RecordingSession, service: str) -> None:
        self._session = session
        self._service = service

    def __getattr__(self, name: str) -> Any:
        def _call(**kwargs: Any) -> Any:
            self._session.calls.append(f"{self._service}.{name}")
            assert _READ_ONLY_METHOD.match(name), (
                f"plan builder called a non-read method: {self._service}.{name} "
                "— acceptance #5 violated"
            )
            key = (self._service, name)
            value = self._session.responses.get(key)
            if isinstance(value, Exception):
                raise value
            if value is None:
                raise AssertionError(f"no scripted response for {key}")
            return value

        return _call


class RecordingSession:
    """Scripted fake boto3.Session that refuses any mutating method."""

    def __init__(self, responses: dict[tuple[str, str], Any]) -> None:
        self.responses = responses
        self.calls: list[str] = []

    def client(self, service: str, **_kw: Any) -> RecordingClient:
        return RecordingClient(self, service)


def _err(code: str, op: str = "Op") -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": code}}, op)


def _gd_disabled() -> dict[tuple[str, str], Any]:
    return {("guardduty", "list_detectors"): {"DetectorIds": []}}


def _simulate_ok(actions_decision: str = "allowed") -> dict[tuple[str, str], Any]:
    return {("iam", "simulate_principal_policy"): {
        "EvaluationResults": [
            {"EvalActionName": a, "EvalDecision": actions_decision}
            for a in ("guardduty:CreateDetector", "iam:CreateServiceLinkedRole",
                       "config:PutConfigurationRecorder", "config:PutDeliveryChannel",
                       "config:StartConfigurationRecorder", "cloudtrail:CreateTrail",
                       "cloudtrail:StartLogging", "securityhub:EnableSecurityHub",
                       "inspector2:Enable", "access-analyzer:CreateAnalyzer")
        ]
    }}


# --- zero mutating calls (acceptance #5) ------------------------------------------


def test_guardduty_plan_makes_only_read_calls() -> None:
    session = RecordingSession({**_gd_disabled(), **_simulate_ok()})
    calls, probe, checks, _warnings = plan_aws_side(
        session, ACCOUNT, "guardduty", REGION, {"finding_publishing_frequency": "SIX_HOURS"},
    )
    # the RecordingClient assertion is the real guard; belt-and-braces here:
    assert all(_READ_ONLY_METHOD.match(c.split(".", 1)[1]) for c in session.calls)
    assert [c.action for c in calls] == ["create_detector"]
    assert calls[0].params == {"Enable": True, "FindingPublishingFrequency": "SIX_HOURS"}
    assert probe.status == "disabled"
    assert checks[0] == checks[0].model_copy(update={"result": "allowed"})


def test_config_plan_only_read_calls_and_bucket_checks() -> None:
    policy = json.dumps({"Statement": [{
        "Effect": "Allow", "Principal": {"Service": "config.amazonaws.com"},
        "Action": ["s3:PutObject"], "Resource": "*",
    }]})
    session = RecordingSession({
        ("config", "describe_configuration_recorders"): {"ConfigurationRecorders": []},
        ("s3", "get_bucket_location"): {"LocationConstraint": None},  # us-east-1
        ("s3", "get_bucket_policy"): {"Policy": policy},
        ("iam", "get_role"): _err("NoSuchEntityException"),  # SLR missing -> keep call
        **_simulate_ok(),
    })
    calls, _probe, _checks, _warnings = plan_aws_side(
        session, ACCOUNT, "config", REGION, {"bucket_name": "acme-config-logs"},
    )
    assert [c.action for c in calls] == [
        "create_service_linked_role", "put_configuration_recorder",
        "put_delivery_channel", "start_configuration_recorder",
    ]


# --- planning guards --------------------------------------------------------------


def test_plan_refused_when_already_enabled() -> None:
    session = RecordingSession({
        ("guardduty", "list_detectors"): {"DetectorIds": ["d-1"]},
        ("guardduty", "get_detector"): {"Status": "ENABLED", "Features": []},
    })
    with pytest.raises(PlanningError, match="already enabled"):
        plan_aws_side(session, ACCOUNT, "guardduty", REGION, {})


def test_plan_refused_when_probe_unknown() -> None:
    session = RecordingSession({
        ("guardduty", "list_detectors"): _err("AccessDeniedException"),
    })
    with pytest.raises(PlanningError, match="unknown"):
        plan_aws_side(session, ACCOUNT, "guardduty", REGION, {})


def test_plan_refused_when_dependency_unmet() -> None:
    session = RecordingSession({
        ("securityhub", "describe_hub"): _err("InvalidAccessException"),
        ("config", "describe_configuration_recorders"): {"ConfigurationRecorders": []},
    })
    with pytest.raises(PlanningError, match="enable AWS Config first"):
        plan_aws_side(session, ACCOUNT, "securityhub", REGION, {})


# --- prerequisites (spec 5.4) --------------------------------------------------------


def test_missing_bucket_fails_with_cli_and_policy() -> None:
    session = RecordingSession({
        ("config", "describe_configuration_recorders"): {"ConfigurationRecorders": []},
        ("s3", "get_bucket_location"): _err("NoSuchBucket"),
    })
    with pytest.raises(PrerequisiteNotMetError) as exc:
        plan_aws_side(session, ACCOUNT, "config", REGION, {"bucket_name": "missing-bkt"})
    assert "does not exist" in exc.value.message
    assert any("create-bucket" in cli for cli in exc.value.fix_cli)
    assert exc.value.required_bucket_policy is not None
    statements = exc.value.required_bucket_policy["Statement"]
    assert any(s["Action"] == "s3:PutObject" for s in statements)


def test_bucket_policy_without_principal_fails() -> None:
    wrong = json.dumps({"Statement": [{
        "Effect": "Allow", "Principal": {"Service": "someoneelse.amazonaws.com"},
        "Action": "s3:PutObject", "Resource": "*",
    }]})
    session = RecordingSession({
        ("cloudtrail", "describe_trails"): {"trailList": []},
        ("s3", "get_bucket_location"): {"LocationConstraint": None},
        ("s3", "get_bucket_policy"): {"Policy": wrong},
    })
    with pytest.raises(PrerequisiteNotMetError, match="does not allow"):
        plan_aws_side(
            session, ACCOUNT, "cloudtrail", REGION,
            {"trail_name": "t", "bucket_name": "bkt"},
        )


def test_cross_region_bucket_is_warning_not_failure() -> None:
    policy = json.dumps({"Statement": [{
        "Effect": "Allow", "Principal": {"Service": "cloudtrail.amazonaws.com"},
        "Action": "s3:PutObject", "Resource": "*",
    }]})
    session = RecordingSession({
        ("cloudtrail", "describe_trails"): {"trailList": []},
        ("s3", "get_bucket_location"): {"LocationConstraint": "eu-west-1"},
        ("s3", "get_bucket_policy"): {"Policy": policy},
        **_simulate_ok(),
    })
    _calls, _probe, _checks, warnings = plan_aws_side(
        session, ACCOUNT, "cloudtrail", REGION, {"trail_name": "t", "bucket_name": "bkt"},
    )
    assert any("eu-west-1" in w for w in warnings)


def test_existing_slr_is_pruned_from_config_plan() -> None:
    policy = json.dumps({"Statement": [{
        "Effect": "Allow", "Principal": {"Service": "config.amazonaws.com"},
        "Action": "s3:PutObject", "Resource": "*",
    }]})
    session = RecordingSession({
        ("config", "describe_configuration_recorders"): {"ConfigurationRecorders": []},
        ("s3", "get_bucket_location"): {"LocationConstraint": None},
        ("s3", "get_bucket_policy"): {"Policy": policy},
        ("iam", "get_role"): {"Role": {"RoleName": "AWSServiceRoleForConfig"}},
        **_simulate_ok(),
    })
    calls, *_rest = plan_aws_side(session, ACCOUNT, "config", REGION, {"bucket_name": "b"})
    assert "create_service_linked_role" not in [c.action for c in calls]


# --- permission pre-check (spec 5.3) ---------------------------------------------------


def test_simulate_denied_marks_check_denied() -> None:
    session = RecordingSession({
        **_gd_disabled(),
        ("iam", "simulate_principal_policy"): {"EvaluationResults": [
            {"EvalActionName": "guardduty:CreateDetector", "EvalDecision": "explicitDeny"},
        ]},
    })
    _calls, _probe, checks, _warnings = plan_aws_side(session, ACCOUNT, "guardduty", REGION, {})
    assert checks[0].result == "denied"


def test_simulate_unavailable_is_unknown_plus_warning_not_a_block() -> None:
    session = RecordingSession({
        **_gd_disabled(),
        ("iam", "simulate_principal_policy"): _err("AccessDenied"),
    })
    _calls, _probe, checks, warnings = plan_aws_side(session, ACCOUNT, "guardduty", REGION, {})
    assert all(c.result == "unknown" for c in checks)
    assert any("pre-check unavailable" in w for w in warnings)


# --- iam action mapping ------------------------------------------------------------------


def test_iam_action_names() -> None:
    by_key = {
        "guardduty": "guardduty:CreateDetector",
        "access_analyzer": "access-analyzer:CreateAnalyzer",
        "inspector": "inspector2:Enable",
    }
    for key, expected in by_key.items():
        definition = DEFINITIONS[key]
        assert definition.plan is not None
        calls = definition.plan({}, REGION, ACCOUNT.account_id)
        assert iam_action_name(calls[-1]) == expected
    config_plan = DEFINITIONS["config"].plan
    assert config_plan is not None
    slr = config_plan({"bucket_name": "b"}, REGION, ACCOUNT.account_id)[0]
    assert iam_action_name(slr) == "iam:CreateServiceLinkedRole"
