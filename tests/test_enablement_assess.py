"""Severity-from-graph assessment + collector node shape (Phase 5, spec Section 4)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from atlas.collectors.base import CollectionContext, CollectionResult
from atlas.collectors.service_status import ServiceStatusCollector
from atlas.core.registry import Account
from atlas.core.schema import Node
from atlas.enablement.assess import assess_cell, region_counts
from atlas.enablement.probes import ProbeResult

NOW = datetime(2026, 7, 16, tzinfo=UTC)
REGION = "us-east-1"


def _node(resource_type: str, *, state: str | None = None, region: str = REGION) -> Node:
    n = f"{resource_type}-{state or 'x'}"
    return Node(
        id=f"arn:test:{region}:{n}", account_id="123456789012", region=region,
        service="test", resource_type=resource_type, name=n, state=state,
        collected_at=NOW, collection_id="run-1",
    )


def _probe(status: str, service_key: str = "guardduty", detail: str = "d") -> ProbeResult:
    return ProbeResult(service_key=service_key, region=REGION, status=status, detail=detail)  # type: ignore[arg-type]


# --- region tiers (acceptance #4) ---------------------------------------------


def test_disabled_in_busy_region_is_high() -> None:
    nodes = [_node("instance", state="running"), _node("volume"), _node("vpc")]
    cell = assess_cell(
        _probe("disabled"), region_counts(nodes, REGION),
        enablement_role_deployed=True, dependency_status={},
    )
    assert cell.severity == "high"
    assert "compute/data" in cell.severity_reason
    assert cell.enable_available is True


def test_disabled_in_scaffolding_only_region_is_medium() -> None:
    nodes = [_node("vpc"), _node("subnet"), _node("security-group")]
    cell = assess_cell(
        _probe("disabled"), region_counts(nodes, REGION),
        enablement_role_deployed=True, dependency_status={},
    )
    assert cell.severity == "medium"
    assert "crypto-mining" in cell.severity_reason


def test_disabled_in_empty_region_is_low() -> None:
    cell = assess_cell(
        _probe("disabled"), region_counts([], REGION),
        enablement_role_deployed=True, dependency_status={},
    )
    assert cell.severity == "low"
    assert "no resources" in cell.severity_reason


def test_service_status_nodes_do_not_count_as_resources() -> None:
    counts = region_counts([_node("service-status")], REGION)
    assert counts.total == 0


# --- status-driven behaviour -----------------------------------------------------


def test_enabled_has_no_severity_and_blocked_reason() -> None:
    cell = assess_cell(
        _probe("enabled"), region_counts([], REGION),
        enablement_role_deployed=True, dependency_status={},
    )
    assert cell.severity == "none"
    assert cell.enable_available is False
    assert cell.enable_blocked_reason == "already enabled in this region"


def test_partial_capped_at_medium_and_blocked() -> None:
    nodes = [_node("instance", state="running")]
    cell = assess_cell(
        _probe("partial"), region_counts(nodes, REGION),
        enablement_role_deployed=True, dependency_status={},
    )
    assert cell.severity == "medium"  # would be high if fully disabled
    assert cell.enable_available is False
    assert "out of scope" in (cell.enable_blocked_reason or "")


def test_unknown_is_its_own_finding() -> None:
    probe = ProbeResult(
        service_key="guardduty", region=REGION, status="unknown",
        detail="cannot determine — the read role is missing `guardduty:GetDetector`",
        probe_error="AccessDeniedException: guardduty:GetDetector",
    )
    cell = assess_cell(
        probe, region_counts([], REGION),
        enablement_role_deployed=True, dependency_status={},
    )
    assert cell.severity == "unknown"
    assert "guardduty:GetDetector" in cell.severity_reason
    assert cell.enable_available is False


# --- dependencies + role gating ------------------------------------------------------


def test_dependency_unmet_caps_severity_and_blocks() -> None:
    nodes = [_node("instance", state="running")]
    cell = assess_cell(
        _probe("disabled", service_key="securityhub"),
        region_counts(nodes, REGION),
        enablement_role_deployed=True,
        dependency_status={"config": "disabled"},
    )
    assert cell.severity == "medium"  # capped from high
    assert "enable AWS Config first" in cell.severity_reason
    assert cell.dependencies_unmet == ["config"]
    assert cell.enable_available is False
    assert "AWS Config first" in (cell.enable_blocked_reason or "")


def test_dependency_met_does_not_block() -> None:
    cell = assess_cell(
        _probe("disabled", service_key="securityhub"),
        region_counts([], REGION),
        enablement_role_deployed=True,
        dependency_status={"config": "enabled"},
    )
    assert cell.dependencies_unmet == []
    assert cell.enable_available is True


def test_missing_enablement_role_blocks_with_reason() -> None:
    """Acceptance #7: without the role, Enable states exactly why."""
    cell = assess_cell(
        _probe("disabled"), region_counts([], REGION),
        enablement_role_deployed=False, dependency_status={},
    )
    assert cell.enable_available is False
    assert cell.enable_blocked_reason == "enablement role not deployed in this account"


# --- collector node shape -------------------------------------------------------------


def test_collector_emits_one_node_per_service(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_probe(key: str):  # type: ignore[no-untyped-def]
        def _p(session: object, region: str) -> ProbeResult:
            return ProbeResult(service_key=key, region=region, status="disabled", detail="d")
        return _p

    monkeypatch.setattr(
        "atlas.collectors.service_status.PROBES",
        {"guardduty": fake_probe("guardduty"), "config": fake_probe("config")},
    )
    account = Account(alias="a", account_id="123456789012", role_arn="arn:aws:iam::1:role/r")
    ctx = CollectionContext(account=account, run_id="run-1", collected_at=NOW)
    result: CollectionResult = ServiceStatusCollector().collect(
        object(), "123456789012", REGION, ctx  # type: ignore[arg-type]
    )
    assert len(result.nodes) == 2
    node = result.nodes[0]
    assert node.service == "account-config"
    assert node.resource_type == "service-status"
    assert node.state == "disabled"
    assert node.properties["service_key"] == "guardduty"
    assert node.id.endswith("service-status/guardduty")
    assert node.name == "GuardDuty"
