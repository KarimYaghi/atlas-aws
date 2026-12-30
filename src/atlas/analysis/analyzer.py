"""Reachability Analyzer escalation (spec 2.5).

On demand, run AWS-native VPC Reachability Analyzer for an authoritative
verdict and map its result into the same ReachabilityVerdict shape the static
engine produces. The path is always deleted in a finally — it costs money to
leave lying around, and each run bills ~$0.10 (the UI labels the button so).

`map_analysis_to_verdict` is pure and unit-tested; `ReachabilityAnalyzer` wraps
the four EC2 calls (create path → start → poll → delete) around an injected
client so the orchestration is testable with a fake.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import datetime
from typing import Any

from atlas.analysis.models import CheckResult, NodeRef, ReachabilityVerdict
from atlas.logging import get_logger

log = get_logger(__name__)


class ReachabilityAnalyzer:
    def __init__(
        self,
        ec2: Any,
        *,
        timeout_s: float = 60.0,
        interval_s: float = 5.0,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ec2 = ec2
        self._timeout = timeout_s
        self._interval = interval_s
        self._sleep = sleep
        self._clock = clock

    def run(
        self, source_eni: str, dest_eni: str, protocol: str, port: int | None
    ) -> dict[str, Any]:
        """Create a Network Insights path, analyze it, return the analysis.

        The path is deleted in a finally so a failure mid-analysis never leaks a
        billable resource.
        """
        kwargs: dict[str, Any] = {
            "Source": source_eni,
            "Destination": dest_eni,
            "Protocol": protocol,
        }
        if port is not None:
            kwargs["DestinationPort"] = port
        path = self._ec2.create_network_insights_path(**kwargs)
        path_id = path["NetworkInsightsPath"]["NetworkInsightsPathId"]
        analysis_id: str | None = None
        try:
            started = self._ec2.start_network_insights_analysis(
                NetworkInsightsPathId=path_id
            )
            analysis_id = started["NetworkInsightsAnalysis"]["NetworkInsightsAnalysisId"]
            return self._poll(analysis_id)
        finally:
            self._cleanup(path_id, analysis_id)

    def _cleanup(self, path_id: str, analysis_id: str | None) -> None:
        """AWS rejects deleting a path while an analysis exists — delete the
        analysis first. Cleanup failures are logged, never raised: a raise here
        would clobber a successful analysis result (seen live: the first real
        escalation returned 502 AFTER the analysis had succeeded)."""
        if analysis_id is not None:
            try:
                self._ec2.delete_network_insights_analysis(
                    NetworkInsightsAnalysisId=analysis_id
                )
            except Exception as err:
                log.warning("analyzer_cleanup_analysis_failed",
                            analysis_id=analysis_id, error=str(err))
        try:
            self._ec2.delete_network_insights_path(NetworkInsightsPathId=path_id)
        except Exception as err:
            log.warning("analyzer_cleanup_path_failed", path_id=path_id, error=str(err))

    def _poll(self, analysis_id: str) -> dict[str, Any]:
        deadline = self._clock() + self._timeout
        latest: dict[str, Any] = {"Status": "running", "NetworkInsightsAnalysisId": analysis_id}
        while True:
            resp = self._ec2.describe_network_insights_analyses(
                NetworkInsightsAnalysisIds=[analysis_id]
            )
            analyses = resp.get("NetworkInsightsAnalyses") or []
            if analyses:
                latest = analyses[0]
                if latest.get("Status") != "running":
                    return latest
            if self._clock() >= deadline:
                return latest
            self._sleep(self._interval)


def map_analysis_to_verdict(
    analysis: dict[str, Any],
    *,
    source: NodeRef,
    destination: NodeRef,
    protocol: str,
    port: int | None,
    evaluated_at: datetime,
    collection_id: str,
) -> ReachabilityVerdict:
    status = str(analysis.get("Status", "")).lower()
    analysis_id = analysis.get("NetworkInsightsAnalysisId")

    if status == "running":
        return _shell(
            "unknown", source, destination, protocol, port, evaluated_at, collection_id,
            checks=[CheckResult(
                check="analyzer", status="unknown",
                detail="Reachability Analyzer did not finish within the timeout",
                evidence={"analysis_id": analysis_id},
            )],
            unknowns=["analyzer_timeout"],
        )
    if status == "failed":
        return _shell(
            "unknown", source, destination, protocol, port, evaluated_at, collection_id,
            checks=[CheckResult(
                check="analyzer", status="unknown",
                detail=str(analysis.get("StatusMessage") or "Reachability Analyzer failed"),
                evidence={"analysis_id": analysis_id},
            )],
            unknowns=["analyzer_failed"],
        )

    found = bool(analysis.get("NetworkPathFound"))
    checks = _component_checks(analysis)
    if found:
        return _shell(
            "reachable", source, destination, protocol, port, evaluated_at, collection_id,
            checks=checks or [_ok("analyzer", "Reachability Analyzer found a path", analysis_id)],
        )

    blockers = _explanation_blockers(analysis)
    return _shell(
        "blocked", source, destination, protocol, port, evaluated_at, collection_id,
        checks=checks + blockers,
        blockers=blockers or [CheckResult(
            check="analyzer", status="fail",
            detail="Reachability Analyzer found no path (no explanation returned)",
            evidence={"analysis_id": analysis_id, "blocker": "analyzer_no_path"},
        )],
    )


def _component_checks(analysis: dict[str, Any]) -> list[CheckResult]:
    checks: list[CheckResult] = []
    for comp in analysis.get("ForwardPathComponents") or []:
        component = comp.get("Component") or {}
        ref = component.get("Arn") or component.get("Id") or "component"
        seq = comp.get("SequenceNumber")
        checks.append(CheckResult(
            check="analyzer_hop",
            status="pass",
            detail=f"hop {seq}: traffic traverses {ref}",
            evidence={"sequence": seq, "component": ref},
        ))
    return checks


def _explanation_blockers(analysis: dict[str, Any]) -> list[CheckResult]:
    blockers: list[CheckResult] = []
    for exp in analysis.get("Explanations") or []:
        code = exp.get("ExplanationCode") or "unreachable"
        direction = exp.get("Direction")
        blockers.append(CheckResult(
            check="analyzer_explanation",
            status="fail",
            detail=f"{code}" + (f" ({direction})" if direction else ""),
            evidence={"blocker": code, "direction": direction, "explanation": _slim(exp)},
        ))
    return blockers


def _slim(exp: dict[str, Any]) -> dict[str, Any]:
    # keep just the identifying fields — the raw explanation is deeply nested
    keys = ("ExplanationCode", "Direction")
    return {k: exp[k] for k in keys if k in exp}


def _ok(check: str, detail: str, analysis_id: Any) -> CheckResult:
    return CheckResult(check=check, status="pass", detail=detail,
                       evidence={"analysis_id": analysis_id})


def _shell(
    verdict: str,
    source: NodeRef,
    destination: NodeRef,
    protocol: str,
    port: int | None,
    evaluated_at: datetime,
    collection_id: str,
    *,
    checks: list[CheckResult] | None = None,
    blockers: list[CheckResult] | None = None,
    unknowns: list[str] | None = None,
) -> ReachabilityVerdict:
    return ReachabilityVerdict(
        verdict=verdict,
        source=source,
        destination=destination,
        protocol=protocol,
        port=port,
        checks=checks or [],
        blockers=blockers or [],
        unknowns=unknowns or [],
        evaluated_at=evaluated_at,
        collection_id=collection_id,
    )
