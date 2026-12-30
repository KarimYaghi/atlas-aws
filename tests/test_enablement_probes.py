"""Detection probes (Phase 5, spec Section 3).

The two non-negotiables under test: AccessDenied yields `unknown` with the
missing permission NAMED (never `disabled`), and a multi-region CloudTrail
homed elsewhere counts as covering this region.
"""

from __future__ import annotations

from typing import Any

from botocore.exceptions import ClientError, EndpointConnectionError

from atlas.enablement.probes import (
    PROBES,
    SERVICE_KEYS,
    probe_access_analyzer,
    probe_cloudtrail,
    probe_config,
    probe_guardduty,
    probe_inspector,
    probe_securityhub,
)

REGION = "eu-west-1"


def _denied(op: str) -> ClientError:
    return ClientError(
        {"Error": {"Code": "AccessDeniedException", "Message": "nope"}}, op
    )


class FakeSession:
    """Stands in for boto3.Session; hands out one fake client per service."""

    def __init__(self, clients: dict[str, Any]) -> None:
        self._clients = clients

    def client(self, service: str, **_kw: Any) -> Any:
        return self._clients[service]


class FakeClient:
    """Responses keyed by method name; an Exception value is raised instead."""

    def __init__(self, **responses: Any) -> None:
        self._responses = responses

    def __getattr__(self, name: str) -> Any:
        if name not in self._responses:
            raise AssertionError(f"unexpected call: {name}")
        value = self._responses[name]

        def _call(**_kw: Any) -> Any:
            if isinstance(value, Exception):
                raise value
            return value

        return _call


# --- guardduty ------------------------------------------------------------------


def test_guardduty_enabled() -> None:
    session = FakeSession({"guardduty": FakeClient(
        list_detectors={"DetectorIds": ["d-1"]},
        get_detector={"Status": "ENABLED", "Features": [
            {"Name": "S3_DATA_EVENTS", "Status": "ENABLED"},
        ]},
    )})
    r = probe_guardduty(session, REGION)  # type: ignore[arg-type]
    assert r.status == "enabled"
    assert r.evidence["detector_id"] == "d-1"


def test_guardduty_partial_when_sources_off() -> None:
    session = FakeSession({"guardduty": FakeClient(
        list_detectors={"DetectorIds": ["d-1"]},
        get_detector={"Status": "ENABLED", "Features": [
            {"Name": "S3_DATA_EVENTS", "Status": "DISABLED"},
            {"Name": "EKS_AUDIT_LOGS", "Status": "ENABLED"},
        ]},
    )})
    r = probe_guardduty(session, REGION)  # type: ignore[arg-type]
    assert r.status == "partial"
    assert "S3_DATA_EVENTS" in r.detail


def test_guardduty_disabled_no_detector() -> None:
    session = FakeSession({"guardduty": FakeClient(list_detectors={"DetectorIds": []})})
    r = probe_guardduty(session, REGION)  # type: ignore[arg-type]
    assert r.status == "disabled"


def test_guardduty_access_denied_is_unknown_and_names_permission() -> None:
    """Acceptance #2: AccessDenied -> unknown naming the permission, NOT disabled."""
    session = FakeSession({"guardduty": FakeClient(
        list_detectors={"DetectorIds": ["d-1"]},
        get_detector=_denied("GetDetector"),
    )})
    r = probe_guardduty(session, REGION)  # type: ignore[arg-type]
    assert r.status == "unknown"
    assert "guardduty:GetDetector" in r.detail
    assert r.probe_error is not None


def test_transport_failure_is_unknown() -> None:
    err = EndpointConnectionError(endpoint_url="https://x")
    session = FakeSession({"guardduty": FakeClient(list_detectors=err)})
    r = probe_guardduty(session, REGION)  # type: ignore[arg-type]
    assert r.status == "unknown"


# --- config ----------------------------------------------------------------------


def _config_client(recording: bool = True, channels: bool = True,
                   all_supported: bool = True) -> FakeClient:
    return FakeClient(
        describe_configuration_recorders={"ConfigurationRecorders": [
            {"name": "default", "recordingGroup": {"allSupported": all_supported}},
        ]},
        describe_configuration_recorder_status={"ConfigurationRecordersStatus": [
            {"name": "default", "recording": recording},
        ]},
        describe_delivery_channels={"DeliveryChannels": (
            [{"name": "default"}] if channels else []
        )},
    )


def test_config_enabled() -> None:
    session = FakeSession({"config": _config_client()})
    assert probe_config(session, REGION).status == "enabled"  # type: ignore[arg-type]


def test_config_partial_not_recording() -> None:
    session = FakeSession({"config": _config_client(recording=False)})
    r = probe_config(session, REGION)  # type: ignore[arg-type]
    assert r.status == "partial"
    assert "not recording" in r.detail


def test_config_partial_subset() -> None:
    session = FakeSession({"config": _config_client(all_supported=False)})
    r = probe_config(session, REGION)  # type: ignore[arg-type]
    assert r.status == "partial"
    assert "subset" in r.detail


def test_config_disabled() -> None:
    session = FakeSession({"config": FakeClient(
        describe_configuration_recorders={"ConfigurationRecorders": []},
    )})
    assert probe_config(session, REGION).status == "disabled"  # type: ignore[arg-type]


# --- cloudtrail ---------------------------------------------------------------------


def test_cloudtrail_multi_region_shadow_trail_covers_this_region() -> None:
    """Acceptance #3: a multi-region trail homed in us-east-1 covers eu-west-1."""
    session = FakeSession({"cloudtrail": FakeClient(
        describe_trails={"trailList": [{
            "Name": "org-trail", "TrailARN": "arn:aws:cloudtrail:us-east-1:1:trail/org-trail",
            "HomeRegion": "us-east-1", "IsMultiRegionTrail": True,
            "LogFileValidationEnabled": True,
        }]},
        get_trail_status={"IsLogging": True},
    )})
    r = probe_cloudtrail(session, REGION)  # type: ignore[arg-type]
    assert r.status == "enabled"
    assert "us-east-1" in r.detail  # names the home region
    assert r.evidence["home_region"] == "us-east-1"


def test_cloudtrail_single_region_logging_is_partial() -> None:
    session = FakeSession({"cloudtrail": FakeClient(
        describe_trails={"trailList": [{
            "Name": "local", "TrailARN": "arn:t", "HomeRegion": REGION,
            "IsMultiRegionTrail": False, "LogFileValidationEnabled": True,
        }]},
        get_trail_status={"IsLogging": True},
    )})
    r = probe_cloudtrail(session, REGION)  # type: ignore[arg-type]
    assert r.status == "partial"
    assert "single-region" in r.detail


def test_cloudtrail_not_logging_is_partial() -> None:
    session = FakeSession({"cloudtrail": FakeClient(
        describe_trails={"trailList": [{
            "Name": "t", "TrailARN": "arn:t", "HomeRegion": REGION,
            "IsMultiRegionTrail": True, "LogFileValidationEnabled": True,
        }]},
        get_trail_status={"IsLogging": False},
    )})
    r = probe_cloudtrail(session, REGION)  # type: ignore[arg-type]
    assert r.status == "partial"
    assert "IsLogging=false" in r.detail


def test_cloudtrail_disabled_when_nothing_covers_region() -> None:
    session = FakeSession({"cloudtrail": FakeClient(
        describe_trails={"trailList": [{
            "Name": "elsewhere", "TrailARN": "arn:e", "HomeRegion": "ap-south-1",
            "IsMultiRegionTrail": False,
        }]},
    )})
    assert probe_cloudtrail(session, REGION).status == "disabled"  # type: ignore[arg-type]


# --- securityhub ---------------------------------------------------------------------


def test_securityhub_not_subscribed_is_disabled_not_unknown() -> None:
    err = ClientError(
        {"Error": {"Code": "InvalidAccessException", "Message": "not subscribed"}},
        "DescribeHub",
    )
    session = FakeSession({"securityhub": FakeClient(describe_hub=err)})
    assert probe_securityhub(session, REGION).status == "disabled"  # type: ignore[arg-type]


def test_securityhub_enabled_with_standards() -> None:
    session = FakeSession({"securityhub": FakeClient(
        describe_hub={"HubArn": "arn:hub"},
        get_enabled_standards={"StandardsSubscriptions": [{"StandardsArn": "arn:std"}]},
    )})
    assert probe_securityhub(session, REGION).status == "enabled"  # type: ignore[arg-type]


def test_securityhub_zero_standards_is_partial() -> None:
    session = FakeSession({"securityhub": FakeClient(
        describe_hub={"HubArn": "arn:hub"},
        get_enabled_standards={"StandardsSubscriptions": []},
    )})
    assert probe_securityhub(session, REGION).status == "partial"  # type: ignore[arg-type]


def test_securityhub_access_denied_is_unknown() -> None:
    session = FakeSession({"securityhub": FakeClient(describe_hub=_denied("DescribeHub"))})
    r = probe_securityhub(session, REGION)  # type: ignore[arg-type]
    assert r.status == "unknown"
    assert "securityhub:DescribeHub" in r.detail


# --- inspector ------------------------------------------------------------------------


def test_inspector_enabled() -> None:
    session = FakeSession({"inspector2": FakeClient(batch_get_account_status={"accounts": [{
        "state": {"status": "ENABLED"},
        "resourceState": {"ec2": {"status": "ENABLED"}, "ecr": {"status": "ENABLED"}},
    }]})})
    assert probe_inspector(session, REGION).status == "enabled"  # type: ignore[arg-type]


def test_inspector_partial_resource_type_off() -> None:
    session = FakeSession({"inspector2": FakeClient(batch_get_account_status={"accounts": [{
        "state": {"status": "ENABLED"},
        "resourceState": {"ec2": {"status": "ENABLED"}, "lambda": {"status": "DISABLED"}},
    }]})})
    r = probe_inspector(session, REGION)  # type: ignore[arg-type]
    assert r.status == "partial"
    assert "lambda" in r.detail


def test_inspector_disabled() -> None:
    session = FakeSession({"inspector2": FakeClient(batch_get_account_status={"accounts": [{
        "state": {"status": "DISABLED"}, "resourceState": {},
    }]})})
    assert probe_inspector(session, REGION).status == "disabled"  # type: ignore[arg-type]


# --- access analyzer ---------------------------------------------------------------------


def test_access_analyzer_enabled_and_disabled() -> None:
    on = FakeSession({"accessanalyzer": FakeClient(
        list_analyzers={"analyzers": [{"name": "acct", "status": "ACTIVE"}]},
    )})
    off = FakeSession({"accessanalyzer": FakeClient(list_analyzers={"analyzers": []})})
    assert probe_access_analyzer(on, REGION).status == "enabled"  # type: ignore[arg-type]
    assert probe_access_analyzer(off, REGION).status == "disabled"  # type: ignore[arg-type]


# --- registry completeness ------------------------------------------------------------------


def test_probe_registry_covers_all_service_keys() -> None:
    assert set(PROBES) == set(SERVICE_KEYS)
