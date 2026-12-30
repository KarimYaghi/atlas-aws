"""GET /accounts/{alias}/services — the Phase 5 read-only matrix endpoint."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from atlas.config import get_settings
from atlas.core.registry import Account, AccountRegistry
from atlas.db import engine as engine_module
from atlas.db.models import CollectionRunRow, NodeRow
from atlas.enablement.probes import SERVICE_KEYS
from tests.conftest import NOW

TOKEN = "test-token-123"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
ALIAS = "acme"
RUN = "run-services"
BUSY, EMPTY = "us-east-1", "eu-west-1"


def _status_node(service_key: str, region: str, status: str, detail: str = "d",
                 probe_error: str | None = None) -> NodeRow:
    return NodeRow(
        id=f"arn:atlas:account-config:{region}:123456789012:service-status/{service_key}",
        collection_id=RUN, account_id="123456789012", region=region,
        service="account-config", resource_type="service-status",
        name=service_key, state=status, tags={},
        properties={
            "service_key": service_key, "region": region, "status": status,
            "detail": detail, "evidence": {}, "probe_error": probe_error,
        },
        collected_at=NOW,
    )


def _resource_node(resource_type: str, region: str, state: str | None = None) -> NodeRow:
    return NodeRow(
        id=f"arn:test:{region}:{resource_type}", collection_id=RUN,
        account_id="123456789012", region=region, service="test",
        resource_type=resource_type, name=resource_type, state=state,
        tags={}, properties={}, collected_at=NOW,
    )


@pytest.fixture
async def client(
    db_sessionmaker: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[AsyncClient]:
    monkeypatch.setenv("ATLAS_API_TOKEN", TOKEN)
    get_settings.cache_clear()
    engine_module.set_session_factory(db_sessionmaker)
    from atlas.api.routes import services as services_route

    monkeypatch.setattr(services_route, "_pricing_client", None)  # no cost lookups
    from atlas.api.main import create_app

    transport = ASGITransport(app=create_app())
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
    get_settings.cache_clear()


async def _seed(
    db_sessionmaker: async_sessionmaker[AsyncSession], *, enablement_role: str | None = None
) -> None:
    async with db_sessionmaker() as db:
        await AccountRegistry(db).add(Account(
            alias=ALIAS, account_id="123456789012", role_arn="arn:x",
            regions=[BUSY, EMPTY], enablement_role_arn=enablement_role,
        ))
        db.add(CollectionRunRow(id=RUN, account_alias=ALIAS, status="success",
                                started_at=NOW, finished_at=NOW))
        # busy region: real workload + all six status nodes (guardduty off)
        db.add(_resource_node("instance", BUSY, state="running"))
        db.add(_resource_node("volume", BUSY))
        for key in SERVICE_KEYS:
            status = "disabled" if key == "guardduty" else "enabled"
            db.add(_status_node(key, BUSY, status))
        # empty region: status nodes only for guardduty + config; rest missing
        db.add(_status_node("guardduty", EMPTY, "disabled"))
        db.add(_status_node("config", EMPTY, "unknown",
                            detail="cannot determine — the read role is missing `x`",
                            probe_error="AccessDeniedException: x"))
        await db.commit()


def _cell(body: dict[str, Any], key: str, region: str) -> dict[str, Any]:
    service = next(s for s in body["services"] if s["key"] == key)
    return service["cells"][region]  # type: ignore[no-any-return]


async def test_matrix_shape_and_severity_tiers(
    client: AsyncClient, db_sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    await _seed(db_sessionmaker)
    resp = await client.get(f"/api/v1/accounts/{ALIAS}/services", headers=AUTH)
    assert resp.status_code == 200
    body = resp.json()
    assert body["regions"] == [BUSY, EMPTY]
    assert body["enablement_role_deployed"] is False
    assert {s["key"] for s in body["services"]} == set(SERVICE_KEYS)

    # acceptance #4: same disabled service, different severities by region content
    busy_cell = _cell(body, "guardduty", BUSY)
    empty_cell = _cell(body, "guardduty", EMPTY)
    assert busy_cell["status"] == "disabled" and busy_cell["severity"] == "high"
    assert empty_cell["status"] == "disabled" and empty_cell["severity"] == "low"
    assert "compute/data" in busy_cell["severity_reason"]


async def test_role_absent_blocks_with_reason_everywhere(
    client: AsyncClient, db_sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    """Acceptance #7: read-only account -> every Enable states the reason."""
    await _seed(db_sessionmaker)
    body = (await client.get(f"/api/v1/accounts/{ALIAS}/services", headers=AUTH)).json()
    cell = _cell(body, "guardduty", BUSY)
    assert cell["enable_available"] is False
    assert cell["enable_blocked_reason"] == "enablement role not deployed in this account"


async def test_role_present_makes_disabled_cell_available(
    client: AsyncClient, db_sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    await _seed(
        db_sessionmaker, enablement_role="arn:aws:iam::123456789012:role/AtlasEnablementRole"
    )
    body = (await client.get(f"/api/v1/accounts/{ALIAS}/services", headers=AUTH)).json()
    assert body["enablement_role_deployed"] is True
    assert _cell(body, "guardduty", BUSY)["enable_available"] is True
    # enabled cells stay blocked regardless of the role
    assert _cell(body, "cloudtrail", BUSY)["enable_blocked_reason"] == (
        "already enabled in this region"
    )


async def test_missing_status_node_is_unknown_not_collected(
    client: AsyncClient, db_sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    await _seed(db_sessionmaker)
    body = (await client.get(f"/api/v1/accounts/{ALIAS}/services", headers=AUTH)).json()
    cell = _cell(body, "cloudtrail", EMPTY)  # never collected in the empty region
    assert cell["status"] == "unknown"
    assert cell["probe_error"] == "not_collected"
    assert "run a new collection" in cell["detail"]


async def test_unknown_probe_surfaces_missing_permission(
    client: AsyncClient, db_sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    await _seed(db_sessionmaker)
    cell = _cell(
        (await client.get(f"/api/v1/accounts/{ALIAS}/services", headers=AUTH)).json(),
        "config", EMPTY,
    )
    assert cell["status"] == "unknown"
    assert cell["severity"] == "unknown"
    assert "read role is missing" in cell["severity_reason"]


async def test_requires_auth(client: AsyncClient) -> None:
    assert (await client.get(f"/api/v1/accounts/{ALIAS}/services")).status_code == 401
