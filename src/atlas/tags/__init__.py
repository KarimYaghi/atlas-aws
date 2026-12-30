"""Tag compliance (Phase 6 spec Section 5) — MSP billing dies without tags."""

from atlas.tags.compliance import TagComplianceReport, compute_tag_compliance
from atlas.tags.policy import GLOBAL_ALIAS, TagPolicy, TagPolicyStore

__all__ = [
    "GLOBAL_ALIAS",
    "TagComplianceReport",
    "TagPolicy",
    "TagPolicyStore",
    "compute_tag_compliance",
]
