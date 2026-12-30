"""Tag compliance: coverage, scope exclusions, value drift (Phase 6 spec 5)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import datetime
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from atlas.config import get_settings
from atlas.core.registry import Account, AccountRegistry
from atlas.core.schema import Node
from atlas.db import engine as engine_module
from atlas.db.models import CollectionRunRow, NodeRow
from atlas.tags.compliance import compute_tag_compliance
from atlas.tags.policy import GLOBAL_ALIAS, TagPolicy, TagPolicyStore
from tests.conftest import NOW

POLICY = TagPolicy(
    required_keys=["Project", "Env", "Tier"],
    allowed_values={"Env": ["prod", "staging", "dev"]},
    applies_to_types=["instance", "volume", "db-instance"],
)


def _node(
    node_id: str,
    resource_type: str = "instance",
    *,
    service: str = "ec2",
    name: str = "",
    tags: dict[str, str] | None = None,
    properties: dict[str, Any] | None = None,
) -> Node:
    return Node(
        id=node_id,
        account_id="123456789012",
        region="us-east-1",
        service=service,
        resource_type=resource_type,
        name=name or node_id,
        tags=tags or {},
        properties=properties or {},
        collected_at=NOW,
        collection_id="run-1",
    )


def _report(nodes: list[Node], policy: TagPolicy | None = POLICY):  # type: ignore[no-untyped-def]
    return compute_tag_compliance("acme", "run-1", nodes, policy, "account" if policy else None)


def test_full_coverage() -> None:
    tags = {"Project": "atlas", "Env": "prod", "Tier": "web"}
    report = _report([_node("i-1", tags=tags), _node("i-2", tags=tags)])
    assert report.in_scope == 2
    assert report.coverage_pct == 100.0
    assert report.offenders == []
    assert all(k.coverage_pct == 100.0 for k in report.per_key)


def test_missing_and_invalid_values_reported() -> None:
    report = _report(
        [
            _node("i-1", tags={"Project": "atlas", "Env": "prod", "Tier": "web"}),
            _node("i-2", tags={"Project": "atlas"}),  # missing Env, Tier
            _node("i-3", tags={"Project": "atlas", "Env": "qa", "Tier": "db"}),  # Env off-policy
        ]
    )
    assert report.coverage_pct == pytest.approx(33.3)
    by_id = {o.node_id: o for o in report.offenders}
    assert by_id["i-2"].missing == ["Env", "Tier"]
    assert by_id["i-3"].invalid == {"Env": "qa"}
    env = next(k for k in report.per_key if k.key == "Env")
    assert env.present == 2  # present, even if off-policy


def test_out_of_scope_types_and_untaggables_excluded() -> None:
    nodes = [
        _node("i-1", tags={"Project": "a", "Env": "prod", "Tier": "web"}),
        _node("sg-1", "security-group"),  # type not in applies_to
        # AWS-managed things nobody can tag are excluded, not judged:
        _node("cidr:0.0.0.0/0", "cidr", service="network"),
    ]
    report = _report(nodes)
    assert report.in_scope == 1
    assert report.coverage_pct == 100.0


def test_aws_managed_defaults_excluded_when_in_scope_types() -> None:
    policy = TagPolicy(
        required_keys=["Owner"],
        applies_to_types=["security-group", "route-table", "role"],
    )
    nodes = [
        _node("sg-def", "security-group", properties={"GroupName": "default"}),
        _node("rtb-main", "route-table", service="vpc",
              properties={"Associations": [{"Main": True}]}),
        _node("slr", "role", service="iam", name="AWSServiceRoleForConfig",
              properties={"Path": "/aws-service-linked-role/"}),
        _node("sg-app", "security-group", properties={"GroupName": "app"},
              tags={"Owner": "karim"}),
    ]
    report = compute_tag_compliance("acme", "run-1", nodes, policy, "account")
    assert report.excluded == 3
    assert report.in_scope == 1
    assert report.coverage_pct == 100.0


def test_value_drift_detected_case_insensitively() -> None:
    report = _report(
        [
            _node("i-1", tags={"Project": "a", "Env": "prod", "Tier": "web"}),
            _node("i-2", tags={"Project": "a", "Env": "Prod", "Tier": "web"}),
            _node("i-3", tags={"Project": "a", "Env": "prod", "Tier": "web"}),
        ]
    )
    assert len(report.drift) == 1
    drift = report.drift[0]
    assert drift.key == "Env" and drift.canonical == "prod"
    variants = {v.value: v.count for v in drift.variants}
    assert variants == {"prod": 2, "Prod": 1}
    # "Prod" is off the allowed list too — reported as invalid, not hidden
    assert any(o.invalid.get("Env") == "Prod" for o in report.offenders)


def test_no_policy_returns_honest_empty_report() -> None:
    report = _report([_node("i-1")], policy=None)
    assert report.policy is None
    assert report.in_scope == 0
    assert report.coverage_pct == 0.0


# --- policy store + API --------------------------------------------------------


async def test_policy_resolution_prefers_account_over_default(
    db_session: AsyncSession,
) -> None:
    store = TagPolicyStore(db_session)
    assert await store.resolve("acme") == (None, None)
    await store.set(GLOBAL_ALIAS, TagPolicy(required_keys=["Owner"]))
    policy, source = await store.resolve("acme")
    assert source == "default" and policy is not None and policy.required_keys == ["Owner"]
    await store.set("acme", TagPolicy(required_keys=["Project", "Env"]))
    policy, source = await store.resolve("acme")
    assert source == "account" and policy is not None
    assert policy.required_keys == ["Project", "Env"]
    assert await store.delete("acme") is True
    _, source = await store.resolve("acme")
    assert source == "default"


TOKEN = "test-token-123"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
async def client(
    db_sessionmaker: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[AsyncClient]:
    monkeypatch.setenv("ATLAS_API_TOKEN", TOKEN)
    get_settings.cache_clear()
    engine_module.set_session_factory(db_sessionmaker)
    from atlas.api.main import create_app

    transport = ASGITransport(app=create_app())
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
    get_settings.cache_clear()


async def test_tag_compliance_endpoint(
    client: AsyncClient, db_sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    async with db_sessionmaker() as db:
        await AccountRegistry(db).add(
            Account(alias="acme", account_id="123456789012", role_arn="arn:x", regions=[])
        )
        db.add(CollectionRunRow(id="run-1", account_alias="acme", status="success",
                                started_at=NOW, finished_at=NOW))
        for node in (
            _node("i-1", tags={"Project": "a", "Env": "prod", "Tier": "web"}),
            _node("i-2", tags={"Project": "a"}),
        ):
            db.add(NodeRow(
                id=node.id, collection_id="run-1", account_id=node.account_id,
                region=node.region, service=node.service, resource_type=node.resource_type,
                name=node.name, state=None, tags=node.tags, properties=node.properties,
                collected_at=datetime(2026, 7, 15, 12, 0),
            ))
        await db.commit()

    # set policy through the API, then read compliance
    resp = await client.put(
        "/api/v1/accounts/acme/tag-policy",
        json={"required_keys": ["Project", "Env", "Tier"],
              "allowed_values": {"Env": ["prod"]},
              "applies_to_types": ["instance"]},
        headers=AUTH,
    )
    assert resp.status_code == 200
    resp = await client.get("/api/v1/accounts/acme/tag-compliance", headers=AUTH)
    assert resp.status_code == 200
    body = resp.json()
    assert body["in_scope"] == 2 and body["coverage_pct"] == 50.0
    assert body["offenders"][0]["missing"] == ["Env", "Tier"]

    # default policy endpoints
    resp = await client.put(
        "/api/v1/tag-policy/default", json={"required_keys": ["Owner"]}, headers=AUTH
    )
    assert resp.status_code == 200
    resp = await client.get("/api/v1/tag-policy/default", headers=AUTH)
    assert resp.json()["policy"]["required_keys"] == ["Owner"]

    # revert account to default
    resp = await client.delete("/api/v1/accounts/acme/tag-policy", headers=AUTH)
    assert resp.json()["deleted"] is True
    resp = await client.get("/api/v1/accounts/acme/tag-policy", headers=AUTH)
    assert resp.json()["source"] == "default"
