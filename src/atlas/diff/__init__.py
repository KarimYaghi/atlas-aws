"""Graph diff engine (Phase 6 spec Section 2).

What changed between two immutable collection snapshots, classified by
significance, with AWS's own bookkeeping noise filtered out — but never
silently (`GraphDiff.ignored_paths_applied` names every filter that fired,
and `include_noise=True` bypasses filtering entirely).
"""

from atlas.diff.compare import compute_diff
from atlas.diff.models import (
    EdgeChange,
    ExposureChange,
    ExposureDelta,
    GraphDiff,
    NodeChange,
    PropertyChange,
    Significance,
)

__all__ = [
    "EdgeChange",
    "ExposureChange",
    "ExposureDelta",
    "GraphDiff",
    "NodeChange",
    "PropertyChange",
    "Significance",
    "compute_diff",
]
