"""Token accounting + guards (spec 2.1).

Three hard limits, all config-driven: a per-turn `max_tokens`, a per-request
cap on input+output summed across the tool-use loop, and a daily budget tracked
in the `token_usage` table. The first two are enforced inside the agent loop;
the daily one is checked here and surfaces as a 429.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from atlas.db.models import TokenUsageRow


class AiNotConfiguredError(Exception):
    """ATLAS_ANTHROPIC_API_KEY is absent — the AI layer is off (503)."""


class DailyBudgetExceededError(Exception):
    """The daily token budget is spent (429)."""

    def __init__(self, spent: int, budget: int) -> None:
        self.spent = spent
        self.budget = budget
        super().__init__(f"daily AI token budget exhausted ({spent}/{budget})")


def _today() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%d")


class TokenLedger:
    def __init__(self, db: AsyncSession) -> None:
        self._db = db

    async def spent_today(self) -> int:
        stmt = select(
            func.coalesce(func.sum(TokenUsageRow.input_tokens + TokenUsageRow.output_tokens), 0)
        ).where(TokenUsageRow.day == _today())
        return int((await self._db.scalar(stmt)) or 0)

    async def check_daily_budget(self, budget: int) -> None:
        spent = await self.spent_today()
        if spent >= budget:
            raise DailyBudgetExceededError(spent, budget)

    async def record(self, feature: str, input_tokens: int, output_tokens: int) -> None:
        self._db.add(
            TokenUsageRow(
                id=str(uuid.uuid4()),
                day=_today(),
                feature=feature,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                created_at=datetime.now(UTC),
            )
        )
        await self._db.commit()
