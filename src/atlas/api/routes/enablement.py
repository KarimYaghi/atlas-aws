"""Enablement write path API (spec 5.1).

POST /accounts/{alias}/services/{key}/plan   -> Plan (zero mutating AWS calls)
GET  /plans/{plan_id}                        -> Plan + status (expires in 10 min)
POST /plans/{plan_id}/apply                  -> ApplyResult (the ONLY mutating route)
GET  /accounts/{alias}/enablement-audit      -> append-only history

Every rejection is distinct and specific (acceptance #8): confirmation
mismatch, expired plan, drifted state, wrong account, already applied.
"""

import asyncio
import json
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select

from atlas.api.deps import DbSession
from atlas.aws.sessions import SessionFactory
from atlas.core.graph import GraphStore
from atlas.core.registry import Account, AccountRegistry
from atlas.db.models import EnablementAuditRow, NodeRow
from atlas.enablement.definitions import DEFINITIONS
from atlas.enablement.executor import (
    ApplyRejectedError,
    ApplyResult,
    assume_enablement_role,
    execute_calls,
    guard_plan_row,
    recheck_probe,
    validate_confirmation,
    write_audit,
)
from atlas.enablement.planner import (
    Plan,
    PlanningError,
    PrerequisiteNotMetError,
    assemble_plan,
    load_plan,
    plan_aws_side,
    plan_expired,
    store_plan,
)
from atlas.enablement.probes import PROBES, ProbeResult

router = APIRouter(tags=["enablement"])

_session_factory = SessionFactory()

_REJECT_STATUS = {
    "confirmation_mismatch": 422,
    "plan_expired": 410,
    "plan_already_applied": 409,
    "wrong_account": 403,
    "state_drifted": 409,
    "role_not_deployed": 409,
}


class PlanRequest(BaseModel):
    region: str
    fields: dict[str, Any] = Field(default_factory=dict)


class ApplyRequest(BaseModel):
    confirmation: str


def _reject(err: ApplyRejectedError) -> HTTPException:
    return HTTPException(
        status_code=_REJECT_STATUS.get(err.code, 409), detail=f"{err.code}: {err}"
    )


@router.post("/accounts/{alias}/services/{key}/plan")
async def create_plan(
    alias: str, key: str, body: PlanRequest, db: DbSession
) -> dict[str, Any]:
    account = await AccountRegistry(db).get(alias)  # 404 on unknown alias
    definition = DEFINITIONS.get(key)
    if definition is None or definition.plan is None:
        raise HTTPException(status_code=422, detail=f"unknown service {key!r}")
    if account.enablement_role_arn is None:
        raise HTTPException(
            status_code=409,
            detail="role_not_deployed: enablement role not deployed in this account",
        )
    for field in definition.fields:
        if field.required and field.kind == "text" and not body.fields.get(field.key):
            raise HTTPException(status_code=422, detail=f"{field.key} is required")

    loop = asyncio.get_running_loop()
    try:
        calls, probe, checks, warnings = await loop.run_in_executor(
            None,
            lambda: plan_aws_side(
                _session_factory.get_session(account, body.region),
                account, key, body.region, body.fields,
            ),
        )
    except PlanningError as err:
        raise HTTPException(status_code=422, detail=str(err)) from err
    except PrerequisiteNotMetError as err:
        # detail as a JSON string: the error envelope stringifies detail, and a
        # JSON string survives that round-trip for the UI to parse and render
        raise HTTPException(
            status_code=422,
            detail=json.dumps({
                "prerequisite": True,
                "message": err.message,
                "fix_cli": err.fix_cli,
                "required_bucket_policy": err.required_bucket_policy,
            }),
        ) from err

    latest = await GraphStore(db).latest_collection(alias)
    plan = assemble_plan(
        account, key, body.region, calls, probe, checks, warnings,
        collection_id=latest.id if latest else None,
    )
    await store_plan(db, plan)
    return {**plan.model_dump(mode="json"), "status": "pending"}


@router.get("/plans/{plan_id}")
async def get_plan(plan_id: str, db: DbSession) -> dict[str, Any]:
    loaded = await load_plan(db, plan_id)
    if loaded is None:
        raise HTTPException(status_code=404, detail=f"unknown plan {plan_id!r}")
    plan, row = loaded
    return {
        **plan.model_dump(mode="json"),
        "status": row.status,
        "expired": plan_expired(row),
    }


@router.post("/plans/{plan_id}/apply")
async def apply_plan(
    plan_id: str, body: ApplyRequest, request: Request, db: DbSession
) -> dict[str, Any]:
    loaded = await load_plan(db, plan_id)
    if loaded is None:
        raise HTTPException(status_code=404, detail=f"unknown plan {plan_id!r}")
    plan, row = loaded
    account = await AccountRegistry(db).get(row.account_alias)
    started_at = datetime.now(UTC)
    caller = f"api-token@{request.client.host if request.client else 'unknown'}"

    loop = asyncio.get_running_loop()
    try:
        guard_plan_row(plan, row, account)
        validate_confirmation(plan, body.confirmation)
        # S5: re-probe with the READ role immediately before any write
        await loop.run_in_executor(
            None,
            lambda: recheck_probe(
                _session_factory.get_session(account, plan.region), plan
            ),
        )
    except ApplyRejectedError as err:
        # aborted applies are audited too — the attempt is part of the record
        await write_audit(
            db, plan, body.confirmation, caller, f"aborted:{err.code}", [], started_at
        )
        raise _reject(err) from err

    try:
        write_session = await loop.run_in_executor(
            None, assume_enablement_role, account, plan
        )
    except Exception as err:
        await write_audit(
            db, plan, body.confirmation, caller, "aborted:assume_failed", [], started_at
        )
        raise HTTPException(
            status_code=502, detail=f"cannot assume enablement role: {err}"
        ) from err

    results, remaining_cli = await loop.run_in_executor(
        None, execute_calls, write_session, plan
    )
    status = "applied" if all(r.status == "ok" for r in results) else "failed"

    row.status = status
    row.applied_at = datetime.now(UTC)
    audit_id = await write_audit(
        db, plan, body.confirmation, caller, status, results, started_at
    )

    # fresh probe so the UI reflects reality (spec 5.5 step 7)
    probe_after: ProbeResult | None = None
    try:
        refreshed: ProbeResult = await loop.run_in_executor(
            None,
            lambda: PROBES[plan.service_key](
                _session_factory.get_session(account, plan.region), plan.region
            ),
        )
        await _refresh_status_node(db, account, plan, refreshed)
        probe_after = refreshed
    except Exception:  # the apply already happened; reporting must not fail it
        probe_after = None

    return ApplyResult(
        plan_id=plan.id,
        status=status,
        calls=results,
        remaining_cli=remaining_cli,
        probe_after=probe_after,
        audit_id=audit_id,
    ).model_dump(mode="json")


async def _refresh_status_node(
    db: DbSession, account: Account, plan: Plan, probe: ProbeResult
) -> None:
    """Update the latest collection's service-status node in place so the
    matrix shows the new state without waiting for a full re-collection."""
    run = await GraphStore(db).latest_collection(account.alias)
    if run is None:
        return
    node_id = (
        f"arn:atlas:account-config:{plan.region}:{account.account_id}:"
        f"service-status/{plan.service_key}"
    )
    node = await db.get(NodeRow, (node_id, run.id))
    if node is not None:
        node.state = probe.status
        node.properties = probe.model_dump()
        await db.commit()


@router.get("/accounts/{alias}/enablement-audit")
async def enablement_audit(alias: str, db: DbSession) -> dict[str, Any]:
    await AccountRegistry(db).get(alias)  # 404 on unknown alias
    rows = (
        await db.scalars(
            select(EnablementAuditRow)
            .where(EnablementAuditRow.account_alias == alias)
            .order_by(EnablementAuditRow.started_at.desc())
        )
    ).all()
    return {
        "account": alias,
        "entries": [
            {
                "id": r.id,
                "plan_id": r.plan_id,
                "region": r.region,
                "service_key": r.service_key,
                "status": r.status,
                "caller": r.caller,
                "results": r.results_json,
                "started_at": r.started_at.isoformat(),
                "finished_at": r.finished_at.isoformat() if r.finished_at else None,
            }
            for r in rows
        ],
    }
