"""Detection probes — one pure function per service (spec Section 3).

Every probe is `(session, region) -> ProbeResult` and NEVER raises: an
AccessDenied produces status `unknown` with the missing permission named —
reporting "GuardDuty is off" when we simply cannot see it would be the same
class of lie as a false `reachable` verdict in Phase 3.

CloudTrail is region-nuanced: a multi-region trail homed in another region
covers this one, and the probe resolves that via shadow trails instead of
reporting a false "off".
"""

from __future__ import annotations

from typing import Any, Literal

import boto3
from botocore.exceptions import (
    BotoCoreError,
    ClientError,
)
from pydantic import BaseModel, Field

from atlas.aws.sessions import BOTO_CONFIG

SERVICE_KEYS = (
    "guardduty",
    "config",
    "cloudtrail",
    "securityhub",
    "inspector",
    "access_analyzer",
)

_ACCESS_DENIED_CODES = frozenset(
    {"AccessDenied", "AccessDeniedException", "UnauthorizedOperation", "AuthorizationError"}
)


class ProbeResult(BaseModel):
    service_key: str
    region: str
    status: Literal["enabled", "disabled", "partial", "unknown"]
    detail: str  # one human sentence
    evidence: dict[str, Any] = Field(default_factory=dict)
    probe_error: str | None = None  # AccessDenied etc. -> status "unknown"


def _client(session: boto3.Session, service: str, region: str) -> Any:
    return session.client(service, region_name=region, config=BOTO_CONFIG)


def _unknown(service_key: str, region: str, permission: str, err: Exception) -> ProbeResult:
    """AccessDenied and transport failures are `unknown`, never `disabled`."""
    code = ""
    if isinstance(err, ClientError):
        code = str(err.response.get("Error", {}).get("Code", ""))
    if code in _ACCESS_DENIED_CODES:
        detail = f"cannot determine — the read role is missing `{permission}`"
    else:
        detail = f"cannot determine — {code or type(err).__name__} calling {permission}"
    return ProbeResult(
        service_key=service_key,
        region=region,
        status="unknown",
        detail=detail,
        probe_error=f"{code or type(err).__name__}: {permission}",
    )


# --- guardduty ----------------------------------------------------------------


def probe_guardduty(session: boto3.Session, region: str) -> ProbeResult:
    gd = _client(session, "guardduty", region)
    try:
        detector_ids = gd.list_detectors().get("DetectorIds", [])
    except (ClientError, BotoCoreError) as err:
        return _unknown("guardduty", region, "guardduty:ListDetectors", err)
    if not detector_ids:
        return ProbeResult(
            service_key="guardduty", region=region, status="disabled",
            detail="no GuardDuty detector in this region",
        )
    detector_id = detector_ids[0]
    try:
        det = gd.get_detector(DetectorId=detector_id)
    except (ClientError, BotoCoreError) as err:
        return _unknown("guardduty", region, "guardduty:GetDetector", err)

    if str(det.get("Status", "")).upper() != "ENABLED":
        return ProbeResult(
            service_key="guardduty", region=region, status="disabled",
            detail=f"detector {detector_id} exists but is suspended",
            evidence={"detector_id": detector_id, "status": det.get("Status")},
        )

    off_sources = _guardduty_off_sources(det)
    if off_sources:
        return ProbeResult(
            service_key="guardduty", region=region, status="partial",
            detail=f"detector {detector_id} enabled, but {', '.join(off_sources)} off",
            evidence={"detector_id": detector_id, "disabled_sources": off_sources},
        )
    return ProbeResult(
        service_key="guardduty", region=region, status="enabled",
        detail=f"detector {detector_id} enabled with all data sources",
        evidence={"detector_id": detector_id},
    )


def _guardduty_off_sources(det: dict[str, Any]) -> list[str]:
    """Disabled protections, from Features (current API) or DataSources (legacy)."""
    off: list[str] = []
    features = det.get("Features") or []
    if features:
        for feature in features:
            if str(feature.get("Status", "")).upper() == "DISABLED":
                off.append(str(feature.get("Name", "?")))
        return off
    sources = det.get("DataSources") or {}
    for name, key in (("S3 protection", "S3Logs"), ("Kubernetes audit", "Kubernetes"),
                      ("malware protection", "MalwareProtection")):
        entry = sources.get(key)
        if entry is None:
            continue
        flat = str(entry)
        if "DISABLED" in flat.upper():
            off.append(name)
    return off


# --- config ---------------------------------------------------------------------


def probe_config(session: boto3.Session, region: str) -> ProbeResult:
    cfg = _client(session, "config", region)
    try:
        recorders = cfg.describe_configuration_recorders().get("ConfigurationRecorders", [])
    except (ClientError, BotoCoreError) as err:
        return _unknown("config", region, "config:DescribeConfigurationRecorders", err)
    if not recorders:
        return ProbeResult(
            service_key="config", region=region, status="disabled",
            detail="no AWS Config recorder in this region",
        )
    recorder = recorders[0]
    name = str(recorder.get("name", ""))
    try:
        statuses = cfg.describe_configuration_recorder_status().get(
            "ConfigurationRecordersStatus", []
        )
    except (ClientError, BotoCoreError) as err:
        return _unknown("config", region, "config:DescribeConfigurationRecorderStatus", err)
    try:
        channels = cfg.describe_delivery_channels().get("DeliveryChannels", [])
    except (ClientError, BotoCoreError) as err:
        return _unknown("config", region, "config:DescribeDeliveryChannels", err)

    recording = any(s.get("recording") for s in statuses)
    group = recorder.get("recordingGroup") or {}
    all_supported = bool(group.get("allSupported"))
    evidence = {
        "recorder": name, "recording": recording,
        "delivery_channels": [c.get("name") for c in channels],
        "all_supported": all_supported,
    }
    if not recording:
        return ProbeResult(
            service_key="config", region=region, status="partial",
            detail=f"recorder {name} exists but is not recording",
            evidence=evidence,
        )
    if not channels:
        return ProbeResult(
            service_key="config", region=region, status="partial",
            detail=f"recorder {name} recording, but no delivery channel",
            evidence=evidence,
        )
    if not all_supported:
        return ProbeResult(
            service_key="config", region=region, status="partial",
            detail=f"recorder {name} recording only a subset of resource types",
            evidence=evidence,
        )
    return ProbeResult(
        service_key="config", region=region, status="enabled",
        detail=f"recorder {name} recording all resource types with delivery channel",
        evidence=evidence,
    )


# --- cloudtrail -------------------------------------------------------------------


def probe_cloudtrail(session: boto3.Session, region: str) -> ProbeResult:
    ct = _client(session, "cloudtrail", region)
    try:
        # shadow trails expose multi-region trails homed in OTHER regions
        trails = ct.describe_trails(includeShadowTrails=True).get("trailList", [])
    except (ClientError, BotoCoreError) as err:
        return _unknown("cloudtrail", region, "cloudtrail:DescribeTrails", err)

    # trails that cover this region: homed here, or multi-region homed anywhere
    covering = [
        t for t in trails
        if t.get("HomeRegion") == region or t.get("IsMultiRegionTrail")
    ]
    if not covering:
        return ProbeResult(
            service_key="cloudtrail", region=region, status="disabled",
            detail="no CloudTrail trail covers this region",
        )

    best: dict[str, Any] | None = None
    best_logging = False
    for trail in covering:
        arn = trail.get("TrailARN") or trail.get("Name")
        try:
            status = ct.get_trail_status(Name=arn)
        except (ClientError, BotoCoreError) as err:
            return _unknown("cloudtrail", region, "cloudtrail:GetTrailStatus", err)
        if status.get("IsLogging"):
            best, best_logging = trail, True
            if trail.get("IsMultiRegionTrail") and trail.get("LogFileValidationEnabled"):
                break  # can't do better than this
        elif best is None:
            best = trail

    assert best is not None
    name = str(best.get("Name", "?"))
    home = str(best.get("HomeRegion", region))
    multi = bool(best.get("IsMultiRegionTrail"))
    validated = bool(best.get("LogFileValidationEnabled"))
    evidence = {
        "trail": name, "home_region": home, "multi_region": multi,
        "log_file_validation": validated, "is_logging": best_logging,
    }
    if not best_logging:
        return ProbeResult(
            service_key="cloudtrail", region=region, status="partial",
            detail=f"trail {name} exists but IsLogging=false",
            evidence=evidence,
        )
    if not validated:
        return ProbeResult(
            service_key="cloudtrail", region=region, status="partial",
            detail=f"trail {name} logging, but log file validation is off",
            evidence=evidence,
        )
    if not multi:
        return ProbeResult(
            service_key="cloudtrail", region=region, status="partial",
            detail=f"trail {name} logging, but single-region only",
            evidence=evidence,
        )
    where = f"multi-region trail {name}"
    if home != region:
        where += f" (homed in {home})"
    return ProbeResult(
        service_key="cloudtrail", region=region, status="enabled",
        detail=f"{where} is logging with log file validation",
        evidence=evidence,
    )


# --- securityhub ------------------------------------------------------------------


def probe_securityhub(session: boto3.Session, region: str) -> ProbeResult:
    sh = _client(session, "securityhub", region)
    try:
        hub = sh.describe_hub()
    except ClientError as err:
        code = str(err.response.get("Error", {}).get("Code", ""))
        # not-subscribed surfaces as InvalidAccessException / ResourceNotFound —
        # that is a real "disabled", not an unknown
        if code in ("InvalidAccessException", "ResourceNotFoundException"):
            return ProbeResult(
                service_key="securityhub", region=region, status="disabled",
                detail="Security Hub is not enabled in this region",
            )
        return _unknown("securityhub", region, "securityhub:DescribeHub", err)
    except BotoCoreError as err:
        return _unknown("securityhub", region, "securityhub:DescribeHub", err)

    try:
        standards = sh.get_enabled_standards().get("StandardsSubscriptions", [])
    except (ClientError, BotoCoreError) as err:
        return _unknown("securityhub", region, "securityhub:GetEnabledStandards", err)

    evidence = {
        "hub_arn": hub.get("HubArn"),
        "standards": [s.get("StandardsArn") for s in standards],
    }
    if not standards:
        return ProbeResult(
            service_key="securityhub", region=region, status="partial",
            detail="hub enabled, but zero standards enabled",
            evidence=evidence,
        )
    return ProbeResult(
        service_key="securityhub", region=region, status="enabled",
        detail=f"hub enabled with {len(standards)} standard(s)",
        evidence=evidence,
    )


# --- inspector --------------------------------------------------------------------


def probe_inspector(session: boto3.Session, region: str) -> ProbeResult:
    ins = _client(session, "inspector2", region)
    try:
        # accountIds omitted -> the calling account
        accounts = ins.batch_get_account_status().get("accounts", [])
    except (ClientError, BotoCoreError) as err:
        return _unknown("inspector", region, "inspector2:BatchGetAccountStatus", err)
    if not accounts:
        return ProbeResult(
            service_key="inspector", region=region, status="disabled",
            detail="Inspector reports no account status in this region",
        )
    account = accounts[0]
    overall = str((account.get("state") or {}).get("status", "")).upper()
    resource_state = account.get("resourceState") or {}
    off = [
        rtype for rtype, entry in resource_state.items()
        if str((entry or {}).get("status", "")).upper() not in ("ENABLED", "ENABLING")
    ]
    evidence = {"status": overall, "disabled_resource_types": off}
    if overall != "ENABLED":
        return ProbeResult(
            service_key="inspector", region=region, status="disabled",
            detail="Inspector is not enabled in this region",
            evidence=evidence,
        )
    if off:
        return ProbeResult(
            service_key="inspector", region=region, status="partial",
            detail=f"Inspector enabled, but scanning off for: {', '.join(sorted(off))}",
            evidence=evidence,
        )
    return ProbeResult(
        service_key="inspector", region=region, status="enabled",
        detail="Inspector enabled for all resource types",
        evidence=evidence,
    )


# --- access analyzer ----------------------------------------------------------------


def probe_access_analyzer(session: boto3.Session, region: str) -> ProbeResult:
    aa = _client(session, "accessanalyzer", region)
    try:
        analyzers = aa.list_analyzers().get("analyzers", [])
    except (ClientError, BotoCoreError) as err:
        return _unknown("access_analyzer", region, "access-analyzer:ListAnalyzers", err)
    active = [a for a in analyzers if str(a.get("status", "")).upper() == "ACTIVE"]
    if not active:
        return ProbeResult(
            service_key="access_analyzer", region=region, status="disabled",
            detail="no active IAM Access Analyzer in this region",
        )
    names = [str(a.get("name")) for a in active]
    return ProbeResult(
        service_key="access_analyzer", region=region, status="enabled",
        detail=f"active analyzer: {', '.join(names)}",
        evidence={"analyzers": names},
    )


PROBES: dict[str, Any] = {
    "guardduty": probe_guardduty,
    "config": probe_config,
    "cloudtrail": probe_cloudtrail,
    "securityhub": probe_securityhub,
    "inspector": probe_inspector,
    "access_analyzer": probe_access_analyzer,
}
