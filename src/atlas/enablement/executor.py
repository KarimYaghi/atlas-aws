"""Apply executor (spec 5.5) — the ONLY module in the codebase that assumes
AtlasEnablementRole. Never imported by the agent (S3; tests/test_agent_isolation
fails the build if it ever is).

The gauntlet before any AWS call:
1. plan exists, belongs to this account, not expired, not already applied
2. the typed confirmation equals "{alias}/{region}" exactly (S4)
3. the probe is re-run with the READ role — any drift from plan time aborts
   with state_drifted and forces a re-plan (S5, closes the TOCTOU window)

Then: assume the write role (its own ExternalId; session name carries the plan
id so the client account's CloudTrail names what caused each call), execute
SEQUENTIALLY, stop at the first error, record everything. NO rollback —
automated rollback would need destructive permissions, and S2 outranks
convenience: on partial failure the human gets the exact remaining CLI.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any, Literal

import boto3
from botocore.config import Config
from botocore.exceptions import (
    BotoCoreError,
    ClientError,
)
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from atlas.config import get_settings
from atlas.core.registry import Account
from atlas.db.models import EnablementAuditRow, EnablementPlanRow
from atlas.enablement.definitions import PlannedCall
from atlas.enablement.planner import Plan
from atlas.enablement.probes import PROBES, ProbeResult
from atlas.logging import get_logger

log = get_logger(__name__)

ENABLEMENT_BOTO_CONFIG = Config(
    retries={"max_attempts": 3, "mode": "adaptive"},
    user_agent_extra="atlas-enablement/0.1",
)

_BENIGN_EXISTS_CODES = frozenset(
    {"InvalidInputException", "ResourceConflictException", "ConflictException"}
)


class ApplyRejectedError(Exception):
    """Apply refused before any AWS call. `code` is machine-readable and each
    value has its own test (acceptance #8)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code  # confirmation_mismatch | plan_expired | plan_already_applied
        #                 | wrong_account | state_drifted | role_not_deployed


class CallResult(BaseModel):
    action: str
    description: str
    status: Literal["ok", "failed", "skipped"]
    error: str | None = None


class ApplyResult(BaseModel):
    plan_id: str
    status: Literal["applied", "failed"]
    calls: list[CallResult]
    remaining_cli: list[str] = Field(default_factory=list)
    probe_after: ProbeResult | None = None
    audit_id: str


def validate_confirmation(plan: Plan, confirmation: str) -> None:
    expected = f"{plan.account_alias}/{plan.region}"
    if confirmation != expected:
        raise ApplyRejectedError(
            "confirmation_mismatch",
            "confirmation string does not match — type the account alias and "
            "region exactly as shown",
        )


def recheck_probe(read_session: boto3.Session, plan: Plan) -> ProbeResult:
    """S5: the world may have changed between plan and apply."""
    probe: ProbeResult = PROBES[plan.service_key](read_session, plan.region)
    if probe.status != plan.probe_at_plan_time.status:
        raise ApplyRejectedError(
            "state_drifted",
            f"state drifted since the plan was created: was "
            f"{plan.probe_at_plan_time.status!r}, now {probe.status!r} "
            f"({probe.detail}) — re-plan to continue",
        )
    return probe


def assume_enablement_role(account: Account, plan: Plan) -> boto3.Session:
    """The one place ATLAS ever holds write credentials."""
    settings = get_settings()
    if account.profile:
        base = boto3.Session(profile_name=account.profile)
        sts = base.client("sts", config=ENABLEMENT_BOTO_CONFIG)
    else:
        sts = boto3.client("sts", config=ENABLEMENT_BOTO_CONFIG)
    kwargs: dict[str, Any] = {
        "RoleArn": account.enablement_role_arn,
        # the CloudTrail event in the client account names the causing plan
        "RoleSessionName": f"atlas-enablement-{account.alias}-{plan.id[:8]}"[:64],
        "DurationSeconds": 900,  # one apply, not a working session
    }
    if settings.enablement_external_id:
        kwargs["ExternalId"] = settings.enablement_external_id
    creds = sts.assume_role(**kwargs)["Credentials"]
    return boto3.Session(
        aws_access_key_id=creds["AccessKeyId"],
        aws_secret_access_key=creds["SecretAccessKey"],
        aws_session_token=creds["SessionToken"],
        region_name=plan.region,
    )


def execute_calls(
    write_session: boto3.Session, plan: Plan
) -> tuple[list[CallResult], list[str]]:
    """Sequential, stop at first error, never parallel (spec 5.5)."""
    results: list[CallResult] = []
    failed_at: int | None = None
    for index, call in enumerate(plan.calls):
        if failed_at is not None:
            results.append(CallResult(
                action=call.action, description=call.description, status="skipped",
            ))
            continue
        client = write_session.client(call.service, config=ENABLEMENT_BOTO_CONFIG)
        try:
            getattr(client, call.action)(**call.params)
            results.append(CallResult(
                action=call.action, description=call.description, status="ok",
            ))
        except ClientError as err:
            code = str(err.response.get("Error", {}).get("Code", ""))
            if call.idempotent and code in _BENIGN_EXISTS_CODES:
                results.append(CallResult(
                    action=call.action, description=call.description, status="ok",
                    error=f"already existed ({code}) — treated as success",
                ))
                continue
            results.append(CallResult(
                action=call.action, description=call.description, status="failed",
                error=f"{code}: {err.response.get('Error', {}).get('Message', '')}",
            ))
            failed_at = index
        except BotoCoreError as err:
            results.append(CallResult(
                action=call.action, description=call.description, status="failed",
                error=type(err).__name__,
            ))
            failed_at = index

    remaining = [
        render_cli(plan.calls[i], plan.region)
        for i in range(len(plan.calls))
        if failed_at is not None and i >= failed_at
    ]
    return results, remaining


def render_cli(call: PlannedCall, region: str) -> str:
    """The exact aws-cli equivalent of a planned call — handed to the human on
    partial failure so they can finish (or unwind) by hand."""
    service_cli = {"accessanalyzer": "accessanalyzer", "inspector2": "inspector2"}.get(
        call.service, call.service
    )
    action_cli = call.action.replace("_", "-")
    return (
        f"aws {service_cli} {action_cli} --region {region} "
        f"--cli-input-json '{json.dumps(call.params)}'"
    )


async def write_audit(
    db: AsyncSession,
    plan: Plan,
    confirmation: str,
    caller: str,
    status: str,
    results: list[CallResult],
    started_at: datetime,
) -> str:
    """Append-only (spec 5.6); also a warning-level log line — this is the
    highest-consequence thing ATLAS does and it must be conspicuous."""
    audit_id = str(uuid.uuid4())
    db.add(EnablementAuditRow(
        id=audit_id,
        plan_id=plan.id,
        account_alias=plan.account_alias,
        region=plan.region,
        service_key=plan.service_key,
        plan_json=plan.model_dump(mode="json"),
        confirmation=confirmation,
        caller=caller,
        status=status,
        results_json=[r.model_dump() for r in results],
        started_at=started_at,
        finished_at=datetime.now(UTC),
    ))
    await db.commit()
    log.warning(
        "enablement_apply",
        audit_id=audit_id,
        plan_id=plan.id,
        account=plan.account_alias,
        region=plan.region,
        service=plan.service_key,
        status=status,
        caller=caller,
        calls=[r.model_dump() for r in results],
    )
    return audit_id


def guard_plan_row(plan: Plan, row: EnablementPlanRow, account: Account) -> None:
    from atlas.enablement.planner import plan_expired  # local: avoid cycle at import

    if row.account_alias != account.alias:
        raise ApplyRejectedError("wrong_account", "plan belongs to a different account")
    if row.status != "pending":
        raise ApplyRejectedError(
            "plan_already_applied", f"plan was already applied (status {row.status!r})"
        )
    if plan_expired(row):
        raise ApplyRejectedError(
            "plan_expired", "plan is older than 10 minutes — re-plan to continue"
        )
    if account.enablement_role_arn is None:
        raise ApplyRejectedError(
            "role_not_deployed", "enablement role not deployed in this account"
        )
