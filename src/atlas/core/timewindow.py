"""Shared 'since' parsing (Phase 6): ISO 8601 timestamps or relative windows
like 24h / 7d. Neutral home so the API layer and the agent tools share one
implementation without importing each other."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

_WINDOW_RE = re.compile(r"^(\d+)([mhdw])$")
_WINDOW_UNITS = {"m": "minutes", "h": "hours", "d": "days", "w": "weeks"}


def parse_since(value: str) -> datetime | None:
    """ISO 8601 timestamp, or a relative window (30m / 24h / 7d / 2w).
    Returns None when unparseable — callers decide how to complain."""
    match = _WINDOW_RE.match(value.strip())
    if match:
        amount, unit = int(match.group(1)), _WINDOW_UNITS[match.group(2)]
        return datetime.now(UTC) - timedelta(**{unit: amount})
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
