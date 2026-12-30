"""Noise filter (Phase 6 spec 2.1) — property paths whose motion is AWS's own
bookkeeping, not change.

A naive property diff reports every RDS instance as changed on every run
because `LatestRestorableTime` moves every five minutes. A diff that cries
wolf on every run is one nobody reads, which is worse than no diff.

Rules for this file:
- every entry carries a comment justifying it;
- paths are dotted, `[*]` is an array wildcard;
- the filter is NEVER silent — `GraphDiff.ignored_paths_applied` names every
  path that actually matched, and `include_noise=True` bypasses filtering;
- when unsure whether a field is noise, LEAVE IT IN and let the classifier
  mark it cosmetic. A cosmetic change is a nuisance; a suppressed real
  change is a bug.
"""

from __future__ import annotations

from typing import Any

# Node bookkeeping fields that differ on every run by construction. These are
# excluded structurally (the comparator only looks at name/state/tags/
# properties) — listed here so the exclusion is documented, not implicit.
GLOBAL_IGNORED: list[str] = ["collected_at", "collection_id"]

IGNORED_PATHS: dict[str, list[str]] = {
    "db-instance": [
        # advances every ~5 minutes as RDS moves the point-in-time-restore horizon
        "properties.LatestRestorableTime",
        # transient during a modification; empties itself when the change lands
        # (the changed target value then shows up in its real property)
        "properties.PendingModifiedValues",
        # flaps during maintenance/backup windows (backing-up -> available);
        # real transitions still report via the normalized top-level `state`
        "properties.DBInstanceStatus",
    ],
    "db-cluster": [
        # both restore-horizon timestamps advance continuously
        "properties.LatestRestorableTime",
        "properties.EarliestRestorableTime",
        # same maintenance flap as DBInstanceStatus; `state` carries the signal
        "properties.Status",
    ],
    "db-snapshot": [
        # creation progress percentage; the terminal state change is the signal
        "properties.PercentProgress",
    ],
    "db-cluster-snapshot": [
        # creation progress percentage; the terminal state change is the signal
        "properties.PercentProgress",
    ],
    "instance": [
        # AWS billing bookkeeping timestamp, moves without any user action
        "properties.UsageOperationUpdateTime",
        # timestamped duplicate of the stop/start transition already reported
        # via the top-level `state` change
        "properties.StateTransitionReason",
    ],
    "eni": [
        # attach timestamp; the attachment itself changing is an edge change
        "properties.Attachment.AttachTime",
        # attaching -> attached transition flap around a real attachment event;
        # the attachment appearing/disappearing is the reported signal
        "properties.Attachment.Status",
    ],
    "subnet": [
        # breathes on its own as ENIs (including AWS-managed ones) come and
        # go — found live: back-to-back collections differed by one IP. The
        # ENI/attachment changes themselves are the reported signal.
        "properties.AvailableIpAddressCount",
    ],
    "auto-scaling-group": [
        # Pending -> InService flap during a scale event; the instance list
        # itself changing (and the MEMBER_OF edges) is the reported signal.
        # HealthStatus is deliberately NOT ignored — Unhealthy is real signal.
        "properties.Instances[*].LifecycleState",
    ],
    "snapshot": [
        # creation progress percentage ("73%"); completion reports via state
        "properties.Progress",
    ],
    "image": [
        # moves every time any instance launches from the AMI
        "properties.LastLaunchedTime",
    ],
    "role": [
        # moves on every use of the role — pure access bookkeeping
        "properties.RoleLastUsed",
    ],
}


def _parse(path: str) -> list[tuple[str, bool]]:
    """'properties.Instances[*].LifecycleState' -> segments with wildcard flags."""
    segments: list[tuple[str, bool]] = []
    for raw in path.split("."):
        if raw.endswith("[*]"):
            segments.append((raw[:-3], True))
        else:
            segments.append((raw, False))
    return segments


def _remove(value: Any, segments: list[tuple[str, bool]], i: int = 0) -> bool:
    """Remove the path from a (mutable) nested dict; True if anything matched."""
    key, wildcard = segments[i]
    if not isinstance(value, dict) or key not in value:
        return False
    last = i == len(segments) - 1
    if wildcard:
        items = value[key]
        if not isinstance(items, list):
            return False
        if last:  # degenerate trailing wildcard: drop the whole array
            del value[key]
            return True
        hit = False
        for element in items:
            if _remove(element, segments, i + 1):
                hit = True
        return hit
    if last:
        del value[key]
        return True
    return _remove(value[key], segments, i + 1)


def strip_noise(resource_type: str, view: dict[str, Any]) -> list[str]:
    """Strip this type's ignored paths from a comparison view IN PLACE.

    `view` must be a deep copy the caller owns. Returns the paths that
    actually matched, so the response can disclose what was filtered.
    """
    applied: list[str] = []
    for path in IGNORED_PATHS.get(resource_type, []):
        if _remove(view, _parse(path)):
            applied.append(f"{resource_type}:{path}")
    return applied
