"""Tag policy storage (Phase 6 spec Section 5).

One policy per account; the '*' row is the global default that applies to
accounts without their own.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from atlas.db.models import TagPolicyRow

GLOBAL_ALIAS = "*"

# a sensible starting scope: billable, taggable workload types. Not everything
# should be judged — synthetic nodes and AWS-managed defaults are excluded in
# compliance.py regardless of this list.
DEFAULT_APPLIES_TO = [
    "instance",
    "volume",
    "snapshot",
    "db-instance",
    "db-cluster",
    "load-balancer",
    "function",
    "bucket",
    "nat-gateway",
    "auto-scaling-group",
]


class TagPolicy(BaseModel):
    required_keys: list[str] = Field(default_factory=list)
    # key -> allowed values; keys absent here accept any value
    allowed_values: dict[str, list[str]] = Field(default_factory=dict)
    applies_to_types: list[str] = Field(default_factory=lambda: list(DEFAULT_APPLIES_TO))


PolicySource = Literal["account", "default"]


class TagPolicyStore:
    def __init__(self, db: AsyncSession) -> None:
        self._db = db

    async def resolve(self, alias: str) -> tuple[TagPolicy | None, PolicySource | None]:
        """The policy in force for an account: its own, else the global default."""
        row = await self._db.get(TagPolicyRow, alias)
        if row is not None:
            return _to_model(row), "account"
        fallback = await self._db.get(TagPolicyRow, GLOBAL_ALIAS)
        if fallback is not None:
            return _to_model(fallback), "default"
        return None, None

    async def get(self, alias: str) -> TagPolicy | None:
        row = await self._db.get(TagPolicyRow, alias)
        return _to_model(row) if row else None

    async def set(self, alias: str, policy: TagPolicy) -> None:
        row = await self._db.get(TagPolicyRow, alias)
        if row is None:
            row = TagPolicyRow(account_alias=alias)
            self._db.add(row)
        row.required_keys = list(policy.required_keys)
        row.allowed_values = {k: list(v) for k, v in policy.allowed_values.items()}
        row.applies_to_types = list(policy.applies_to_types)
        await self._db.commit()

    async def delete(self, alias: str) -> bool:
        row = await self._db.get(TagPolicyRow, alias)
        if row is None:
            return False
        await self._db.delete(row)
        await self._db.commit()
        return True


def _to_model(row: TagPolicyRow) -> TagPolicy:
    return TagPolicy(
        required_keys=list(row.required_keys or []),
        allowed_values={k: list(v) for k, v in (row.allowed_values or {}).items()},
        applies_to_types=list(row.applies_to_types or []),
    )
