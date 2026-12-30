"""Reachability Analyzer escalation: orchestration + result mapping (spec 2.5)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from atlas.analysis.analyzer import ReachabilityAnalyzer, map_analysis_to_verdict
from atlas.analysis.models import NodeRef

NOW = datetime(2026, 7, 15, 12, 0, 0, tzinfo=UTC)
SRC = NodeRef(id="i-web", name="web", resource_type="instance")
DST = NodeRef(id="i-db", name="db", resource_type="instance")


def _map(analysis: dict[str, Any]):
    return map_analysis_to_verdict(
        analysis, source=SRC, destination=DST, protocol="tcp", port=5432,
        evaluated_at=NOW, collection_id="run-1",
    )


class FakeEc2:
    def __init__(self, analyses: list[dict[str, Any]], *, fail_on: str | None = None) -> None:
        self.calls: list[str] = []
        self._analyses = analyses
        self._fail_on = fail_on

    def create_network_insights_path(self, **kw: Any) -> dict[str, Any]:
        self.calls.append("create")
        if self._fail_on == "create":
            raise RuntimeError("boom")
        return {"NetworkInsightsPath": {"NetworkInsightsPathId": "nip-1"}}

    def start_network_insights_analysis(self, **kw: Any) -> dict[str, Any]:
        self.calls.append("start")
        if self._fail_on == "start":
            raise RuntimeError("boom")
        return {"NetworkInsightsAnalysis": {"NetworkInsightsAnalysisId": "nia-1"}}

    def describe_network_insights_analyses(self, **kw: Any) -> dict[str, Any]:
        self.calls.append("describe")
        return {"NetworkInsightsAnalyses": [self._analyses.pop(0)]}

    def delete_network_insights_analysis(self, **kw: Any) -> dict[str, Any]:
        self.calls.append("delete_analysis")
        if self._fail_on == "delete_analysis":
            raise RuntimeError("boom")
        return {}

    def delete_network_insights_path(self, **kw: Any) -> dict[str, Any]:
        self.calls.append("delete")
        if self._fail_on == "delete":
            raise RuntimeError("boom")
        return {}


# --- orchestration -----------------------------------------------------------


def test_run_polls_until_done_and_deletes() -> None:
    ec2 = FakeEc2([
        {"Status": "running", "NetworkInsightsAnalysisId": "nia-1"},
        {"Status": "succeeded", "NetworkPathFound": True, "NetworkInsightsAnalysisId": "nia-1"},
    ])
    analyzer = ReachabilityAnalyzer(ec2, interval_s=0, sleep=lambda _s: None)
    result = analyzer.run("eni-a", "eni-b", "tcp", 5432)
    assert result["Status"] == "succeeded"
    # analysis MUST be deleted before the path — AWS rejects the reverse order
    assert ec2.calls == ["create", "start", "describe", "describe", "delete_analysis", "delete"]


def test_run_deletes_path_even_on_failure() -> None:
    ec2 = FakeEc2([], fail_on="start")
    analyzer = ReachabilityAnalyzer(ec2, sleep=lambda _s: None)
    with pytest.raises(RuntimeError):
        analyzer.run("eni-a", "eni-b", "tcp", 5432)
    assert "delete" in ec2.calls  # cleaned up in finally
    assert "delete_analysis" not in ec2.calls  # no analysis ever started


def test_cleanup_failure_never_masks_the_result() -> None:
    """Seen live: path deletion raised AnalysisExistsForNetworkInsightsPath and
    turned a SUCCESSFUL analysis into a 502. Cleanup errors must be swallowed."""
    ec2 = FakeEc2(
        [{"Status": "succeeded", "NetworkPathFound": True, "NetworkInsightsAnalysisId": "nia-1"}],
        fail_on="delete",
    )
    analyzer = ReachabilityAnalyzer(ec2, interval_s=0, sleep=lambda _s: None)
    result = analyzer.run("eni-a", "eni-b", "tcp", 5432)  # must not raise
    assert result["Status"] == "succeeded"
    assert "delete_analysis" in ec2.calls and "delete" in ec2.calls


def test_run_times_out_returns_running() -> None:
    clock = iter([0.0, 100.0, 200.0])
    ec2 = FakeEc2([{"Status": "running", "NetworkInsightsAnalysisId": "nia-1"}])
    analyzer = ReachabilityAnalyzer(
        ec2, timeout_s=10, interval_s=0, sleep=lambda _s: None, clock=lambda: next(clock)
    )
    result = analyzer.run("eni-a", "eni-b", "tcp", 5432)
    assert result["Status"] == "running"
    assert "delete" in ec2.calls


# --- mapping -----------------------------------------------------------------


def test_map_path_found_reachable() -> None:
    v = _map({
        "Status": "succeeded",
        "NetworkPathFound": True,
        "NetworkInsightsAnalysisId": "nia-1",
        "ForwardPathComponents": [
            {"SequenceNumber": 1, "Component": {"Id": "eni-a", "Arn": "arn:eni-a"}},
            {"SequenceNumber": 2, "Component": {"Id": "eni-b", "Arn": "arn:eni-b"}},
        ],
    })
    assert v.verdict == "reachable"
    assert sum(1 for c in v.checks if c.check == "analyzer_hop") == 2


def test_map_no_path_blocked_with_explanation() -> None:
    v = _map({
        "Status": "succeeded",
        "NetworkPathFound": False,
        "NetworkInsightsAnalysisId": "nia-1",
        "Explanations": [{"ExplanationCode": "ENI_SG_RULES_MISMATCH", "Direction": "ingress"}],
    })
    assert v.verdict == "blocked"
    assert any(b.evidence.get("blocker") == "ENI_SG_RULES_MISMATCH" for b in v.blockers)


def test_map_failed_is_unknown() -> None:
    v = _map({"Status": "failed", "StatusMessage": "insufficient permissions"})
    assert v.verdict == "unknown"
    assert v.unknowns == ["analyzer_failed"]


def test_map_running_is_unknown() -> None:
    v = _map({"Status": "running"})
    assert v.verdict == "unknown"
    assert v.unknowns == ["analyzer_timeout"]
