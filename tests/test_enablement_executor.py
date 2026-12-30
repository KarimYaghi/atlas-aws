"""Executor guards + sequential execution (spec 5.5, acceptance #8): wrong
confirmation, expired plan, drifted state, wrong account and already-applied
each fail with a DISTINCT machine-readable code."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from botocore.exceptions import ClientError

from atlas.core.registry import Account
from atlas.db.models import EnablementPlanRow
from atlas.enablement.definitions import PlannedCall
from atlas.enablement.executor import (
    ApplyRejectedError,
    execute_calls,
    guard_plan_row,
    recheck_probe,
    render_cli,
    validate_confirmation,
)
from atlas.enablement.planner import PermissionCheck, Plan
from atlas.enablement.probes import ProbeResult

REGION = "us-east-1"
NOW = datetime.now(UTC)

ACCOUNT = Account(
    alias="acme",
    account_id="123456789012",
    role_arn="arn:x",
    enablement_role_arn="arn:aws:iam::123456789012:role/AtlasEnablementRole",
)


def _plan(status: str = "disabled") -> Plan:
    return Plan(
        id="11111111-2222-3333-4444-555555555555",
        account_alias="acme",
        region=REGION,
        service_key="guardduty",
        calls=[
            PlannedCall(service="guardduty", action="create_detector",
                        params={"Enable": True}, description="create detector"),
            PlannedCall(service="guardduty", action="create_detector",
                        params={"Enable": True}, description="second call",
                        idempotent=True),
        ],
        probe_at_plan_time=ProbeResult(
            service_key="guardduty", region=REGION, status=status, detail="d",  # type: ignore[arg-type]
        ),
        permission_check=[PermissionCheck(action="guardduty:CreateDetector", result="allowed")],
        expires_at=NOW + timedelta(minutes=10),
        created_at=NOW,
    )


def _row(
    *, alias: str = "acme", status: str = "pending", expired: bool = False
) -> EnablementPlanRow:
    plan = _plan()
    return EnablementPlanRow(
        id=plan.id, account_alias=alias, region=REGION, service_key="guardduty",
        plan_json=plan.model_dump(mode="json"), status=status,
        created_at=NOW - timedelta(minutes=20 if expired else 1),
        expires_at=NOW - timedelta(minutes=10) if expired else NOW + timedelta(minutes=9),
    )


def _code(excinfo: pytest.ExceptionInfo[ApplyRejectedError]) -> str:
    return excinfo.value.code


# --- the distinct rejection codes (acceptance #8) ---------------------------------


def test_wrong_confirmation_string() -> None:
    with pytest.raises(ApplyRejectedError) as exc:
        validate_confirmation(_plan(), "acme/eu-west-1")
    assert _code(exc) == "confirmation_mismatch"


def test_correct_confirmation_passes() -> None:
    validate_confirmation(_plan(), "acme/us-east-1")  # no raise


def test_expired_plan() -> None:
    with pytest.raises(ApplyRejectedError) as exc:
        guard_plan_row(_plan(), _row(expired=True), ACCOUNT)
    assert _code(exc) == "plan_expired"


def test_already_applied_plan() -> None:
    with pytest.raises(ApplyRejectedError) as exc:
        guard_plan_row(_plan(), _row(status="applied"), ACCOUNT)
    assert _code(exc) == "plan_already_applied"


def test_wrong_account() -> None:
    with pytest.raises(ApplyRejectedError) as exc:
        guard_plan_row(_plan(), _row(alias="other"), ACCOUNT)
    assert _code(exc) == "wrong_account"


def test_role_not_deployed() -> None:
    readonly = ACCOUNT.model_copy(update={"enablement_role_arn": None})
    with pytest.raises(ApplyRejectedError) as exc:
        guard_plan_row(_plan(), _row(), readonly)
    assert _code(exc) == "role_not_deployed"


def test_state_drift_aborts(monkeypatch: pytest.MonkeyPatch) -> None:
    """S5: probe at apply time differs from plan time -> state_drifted."""
    monkeypatch.setitem(
        __import__("atlas.enablement.executor", fromlist=["PROBES"]).PROBES,
        "guardduty",
        lambda session, region: ProbeResult(
            service_key="guardduty", region=region, status="enabled", detail="now on",
        ),
    )
    with pytest.raises(ApplyRejectedError) as exc:
        recheck_probe(object(), _plan())
    assert _code(exc) == "state_drifted"
    assert "re-plan" in str(exc.value)


def test_unchanged_state_passes_recheck(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(
        __import__("atlas.enablement.executor", fromlist=["PROBES"]).PROBES,
        "guardduty",
        lambda session, region: ProbeResult(
            service_key="guardduty", region=region, status="disabled", detail="still off",
        ),
    )
    probe = recheck_probe(object(), _plan())
    assert probe.status == "disabled"


# --- sequential execution ------------------------------------------------------------


class FakeWriteClient:
    def __init__(self, session: FakeWriteSession, service: str) -> None:
        self._session = session
        self._service = service

    def __getattr__(self, name: str) -> Any:
        def _call(**kwargs: Any) -> Any:
            self._session.calls.append(name)
            outcome = self._session.script.pop(0)
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

        return _call


class FakeWriteSession:
    def __init__(self, script: list[Any]) -> None:
        self.script = script
        self.calls: list[str] = []

    def client(self, service: str, **_kw: Any) -> FakeWriteClient:
        return FakeWriteClient(self, service)


def _client_error(code: str) -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": "boom"}}, "CreateDetector")


def test_execute_stops_at_first_error_and_hands_back_cli() -> None:
    session = FakeWriteSession([_client_error("BadRequestException")])
    results, remaining = execute_calls(session, _plan())
    assert [r.status for r in results] == ["failed", "skipped"]
    assert len(session.calls) == 1  # second call never attempted
    assert len(remaining) == 2  # failed call + skipped call, as exact CLI
    assert remaining[0].startswith("aws guardduty create-detector --region us-east-1")


def test_execute_all_ok() -> None:
    session = FakeWriteSession([{}, {}])
    results, remaining = execute_calls(session, _plan())
    assert [r.status for r in results] == ["ok", "ok"]
    assert remaining == []


def test_idempotent_call_treats_already_exists_as_success() -> None:
    session = FakeWriteSession([{}, _client_error("ConflictException")])
    results, remaining = execute_calls(session, _plan())
    assert [r.status for r in results] == ["ok", "ok"]
    assert "already existed" in (results[1].error or "")
    assert remaining == []


def test_non_idempotent_call_fails_on_conflict() -> None:
    session = FakeWriteSession([_client_error("ConflictException")])
    results, _ = execute_calls(session, _plan())
    assert results[0].status == "failed"  # first call is NOT idempotent


def test_render_cli_is_copy_ready() -> None:
    call = PlannedCall(
        service="cloudtrail", action="start_logging",
        params={"Name": "atlas-trail"}, description="start",
    )
    cli = render_cli(call, "eu-west-1")
    assert cli == (
        'aws cloudtrail start-logging --region eu-west-1 '
        '--cli-input-json \'{"Name": "atlas-trail"}\''
    )


def test_every_audit_status_fits_the_column() -> None:
    """Postgres enforces String(32); SQLite (tests) does not — assert here so
    a new rejection code cannot reintroduce the truncation crash found live."""
    codes = [
        "confirmation_mismatch", "plan_expired", "plan_already_applied",
        "wrong_account", "state_drifted", "role_not_deployed", "assume_failed",
    ]
    statuses = ["applied", "failed", *[f"aborted:{c}" for c in codes]]
    for status in statuses:
        assert len(status) <= 32, f"{status!r} exceeds enablement_audit.status width"
