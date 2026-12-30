"""Plan → confirm → apply flow over the API, with all AWS calls faked."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from atlas.config import get_settings
from atlas.core.registry import Account, AccountRegistry
from atlas.db import engine as engine_module
from atlas.db.models import EnablementAuditRow
from atlas.enablement.definitions import DEFINITIONS
from atlas.enablement.planner import PermissionCheck
from atlas.enablement.probes import ProbeResult

TOKEN = "test-token-123"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
ALIAS = "acme"
REGION = "us-east-1"
ROLE = "arn:aws:iam::123456789012:role/AtlasEnablementRole"


def _probe(status: str = "disabled") -> ProbeResult:
    return ProbeResult(
        service_key="guardduty", region=REGION, status=status, detail="d",  # type: ignore[arg-type]
    )


@pytest.fixture
async def client(
    db_sessionmaker: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[AsyncClient]:
    monkeypatch.setenv("ATLAS_API_TOKEN", TOKEN)
    get_settings.cache_clear()
    engine_module.set_session_factory(db_sessionmaker)

    from atlas.api.routes import enablement as route

    # the AWS side, faked at the route seam: plan probe + simulate...
    def fake_plan_aws_side(
        session: Any, account: Account, key: str, region: str, fields: dict[str, Any]
    ) -> Any:
        definition = DEFINITIONS[key]
        assert definition.plan is not None
        calls = definition.plan(fields, region, account.account_id)
        checks = [PermissionCheck(action="guardduty:CreateDetector", result="allowed")]
        return calls, _probe(), checks, ["test warning"]

    # ...the pre-apply recheck (no drift by default)...
    monkeypatch.setattr(route, "plan_aws_side", fake_plan_aws_side)
    monkeypatch.setattr(route, "recheck_probe", lambda session, plan: _probe())
    # ...the write session + calls...
    monkeypatch.setattr(route, "assume_enablement_role", lambda account, plan: object())

    from atlas.enablement.executor import CallResult

    monkeypatch.setattr(
        route, "execute_calls",
        lambda session, plan: (
            [CallResult(action=c.action, description=c.description, status="ok")
             for c in plan.calls],
            [],
        ),
    )
    # session factory must never be reached for real
    monkeypatch.setattr(
        route._session_factory, "get_session", lambda account, region: object()
    )
    monkeypatch.setattr(route, "PROBES", {"guardduty": lambda s, r: _probe("enabled")})

    from atlas.api.main import create_app

    transport = ASGITransport(app=create_app())
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
    get_settings.cache_clear()


async def _seed(
    db_sessionmaker: async_sessionmaker[AsyncSession], *, role: str | None = ROLE
) -> None:
    async with db_sessionmaker() as db:
        await AccountRegistry(db).add(Account(
            alias=ALIAS, account_id="123456789012", role_arn="arn:x",
            regions=[REGION], enablement_role_arn=role,
        ))


async def _make_plan(client: AsyncClient) -> dict[str, Any]:
    resp = await client.post(
        f"/api/v1/accounts/{ALIAS}/services/guardduty/plan",
        headers=AUTH,
        json={"region": REGION, "fields": {"finding_publishing_frequency": "SIX_HOURS"}},
    )
    assert resp.status_code == 200, resp.text
    return dict(resp.json())


async def test_plan_requires_enablement_role(
    client: AsyncClient, db_sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    await _seed(db_sessionmaker, role=None)
    resp = await client.post(
        f"/api/v1/accounts/{ALIAS}/services/guardduty/plan",
        headers=AUTH, json={"region": REGION, "fields": {}},
    )
    assert resp.status_code == 409
    assert "role_not_deployed" in resp.json()["error"]["message"]


async def test_plan_created_and_fetchable(
    client: AsyncClient, db_sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    await _seed(db_sessionmaker)
    plan = await _make_plan(client)
    assert plan["service_key"] == "guardduty"
    assert plan["calls"][0]["action"] == "create_detector"
    assert plan["permission_check"][0]["result"] == "allowed"
    assert plan["warnings"] == ["test warning"]

    got = await client.get(f"/api/v1/plans/{plan['id']}", headers=AUTH)
    assert got.status_code == 200
    assert got.json()["status"] == "pending"
    assert got.json()["expired"] is False


async def test_apply_wrong_confirmation_is_422_and_audited(
    client: AsyncClient, db_sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    await _seed(db_sessionmaker)
    plan = await _make_plan(client)
    resp = await client.post(
        f"/api/v1/plans/{plan['id']}/apply", headers=AUTH,
        json={"confirmation": "wrong/string"},
    )
    assert resp.status_code == 422
    assert "confirmation_mismatch" in resp.json()["error"]["message"]
    async with db_sessionmaker() as db:
        audits = (await db.scalars(select(EnablementAuditRow))).all()
    assert len(audits) == 1
    assert audits[0].status == "aborted:confirmation_mismatch"


async def test_apply_happy_path_then_replay_rejected(
    client: AsyncClient, db_sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    await _seed(db_sessionmaker)
    plan = await _make_plan(client)
    resp = await client.post(
        f"/api/v1/plans/{plan['id']}/apply", headers=AUTH,
        json={"confirmation": f"{ALIAS}/{REGION}"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "applied"
    assert [c["status"] for c in body["calls"]] == ["ok"]
    assert body["probe_after"]["status"] == "enabled"  # the faked fresh probe
    assert body["audit_id"]

    # the audit row exists and the plan cannot be applied twice
    async with db_sessionmaker() as db:
        audits = (await db.scalars(select(EnablementAuditRow))).all()
    assert [a.status for a in audits] == ["applied"]

    again = await client.post(
        f"/api/v1/plans/{plan['id']}/apply", headers=AUTH,
        json={"confirmation": f"{ALIAS}/{REGION}"},
    )
    assert again.status_code == 409
    assert "plan_already_applied" in again.json()["error"]["message"]

    audit = await client.get(f"/api/v1/accounts/{ALIAS}/enablement-audit", headers=AUTH)
    statuses = [e["status"] for e in audit.json()["entries"]]
    assert "applied" in statuses and "aborted:plan_already_applied" in statuses


async def test_apply_drifted_state_is_409(
    client: AsyncClient, db_sessionmaker: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _seed(db_sessionmaker)
    plan = await _make_plan(client)

    from atlas.api.routes import enablement as route
    from atlas.enablement.executor import ApplyRejectedError

    def drifted(session: Any, p: Any) -> Any:
        raise ApplyRejectedError("state_drifted", "state drifted — re-plan to continue")

    monkeypatch.setattr(route, "recheck_probe", drifted)
    resp = await client.post(
        f"/api/v1/plans/{plan['id']}/apply", headers=AUTH,
        json={"confirmation": f"{ALIAS}/{REGION}"},
    )
    assert resp.status_code == 409
    assert "state_drifted" in resp.json()["error"]["message"]


async def test_apply_expired_plan_is_410(
    client: AsyncClient, db_sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    from datetime import UTC, datetime, timedelta

    await _seed(db_sessionmaker)
    plan = await _make_plan(client)
    async with db_sessionmaker() as db:
        from atlas.db.models import EnablementPlanRow

        row = await db.get(EnablementPlanRow, plan["id"])
        assert row is not None
        row.expires_at = datetime.now(UTC) - timedelta(minutes=1)
        await db.commit()

    resp = await client.post(
        f"/api/v1/plans/{plan['id']}/apply", headers=AUTH,
        json={"confirmation": f"{ALIAS}/{REGION}"},
    )
    assert resp.status_code == 410
    assert "plan_expired" in resp.json()["error"]["message"]


async def test_unknown_plan_404(client: AsyncClient) -> None:
    resp = await client.get("/api/v1/plans/nope", headers=AUTH)
    assert resp.status_code == 404
