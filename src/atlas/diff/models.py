"""Diff data model (Phase 6 spec 2.2).

`GraphDiff` is the contract the API, CLI, UI, digest, and agent tool all
consume. Significance drives every presentation: security first, cosmetic
last and collapsed.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field

from atlas.analysis.models import ExposedResource
from atlas.core.graph import CollectionRun
from atlas.core.schema import Node


class Significance(StrEnum):
    """Deterministic classification (spec 2.3) — no model involved."""

    SECURITY = "security"  # SG rules, NACLs, IAM roles, public IPs, exposure paths
    STRUCTURAL = "structural"  # resource created/destroyed, attachment/membership
    STATE = "state"  # running/stopped, healthy/unhealthy, route active/blackhole
    CONFIG = "config"  # instance type, volume size, engine version
    COSMETIC = "cosmetic"  # tags, names, descriptions


# sort key: security first, cosmetic last
SIGNIFICANCE_RANK: dict[Significance, int] = {
    Significance.SECURITY: 0,
    Significance.STRUCTURAL: 1,
    Significance.STATE: 2,
    Significance.CONFIG: 3,
    Significance.COSMETIC: 4,
}


class PropertyChange(BaseModel):
    path: str  # "properties.InstanceType", "tags.Owner", "state"
    before: Any = None
    after: Any = None


class NodeChange(BaseModel):
    node_id: str
    name: str
    resource_type: str
    region: str
    changes: list[PropertyChange]
    significance: Significance  # max over the individual property changes


class EdgeChange(BaseModel):
    edge_id: str
    relation: str
    source_id: str
    target_id: str
    source_name: str
    target_name: str
    change: Literal["added", "removed", "modified"]
    properties_before: dict[str, Any] | None = None
    properties_after: dict[str, Any] | None = None
    significance: Significance


class ExposureChange(BaseModel):
    """Still exposed in both runs, but the ports/paths/severity moved."""

    node_id: str
    name: str
    resource_type: str
    before: ExposedResource
    after: ExposedResource


class ExposureDelta(BaseModel):
    """Diff of the Phase 3 exposure computation across the two runs (spec
    Section 3). `newly_exposed` is the single most valuable list in ATLAS."""

    newly_exposed: list[ExposedResource] = Field(default_factory=list)
    no_longer_exposed: list[ExposedResource] = Field(default_factory=list)
    changed_exposure: list[ExposureChange] = Field(default_factory=list)


class DiffSummary(BaseModel):
    total_changes: int = 0
    nodes_added: int = 0
    nodes_removed: int = 0
    nodes_changed: int = 0
    edges_added: int = 0
    edges_removed: int = 0
    edges_modified: int = 0
    by_significance: dict[str, int] = Field(default_factory=dict)
    by_type: dict[str, int] = Field(default_factory=dict)  # resource_type / edge:RELATION


class GraphDiff(BaseModel):
    account_alias: str
    run_a: CollectionRun  # a is older
    run_b: CollectionRun
    added_nodes: list[Node] = Field(default_factory=list)
    removed_nodes: list[Node] = Field(default_factory=list)
    changed_nodes: list[NodeChange] = Field(default_factory=list)
    added_edges: list[EdgeChange] = Field(default_factory=list)
    removed_edges: list[EdgeChange] = Field(default_factory=list)
    modified_edges: list[EdgeChange] = Field(default_factory=list)
    exposure_delta: ExposureDelta = Field(default_factory=ExposureDelta)
    summary: DiffSummary = Field(default_factory=DiffSummary)
    # the noise filter is never silent: every ignored path that actually
    # matched, as "resource-type:path" (spec 2.1)
    ignored_paths_applied: list[str] = Field(default_factory=list)
    # honesty notes, e.g. a partial run making missing collectors look like removals
    warnings: list[str] = Field(default_factory=list)
