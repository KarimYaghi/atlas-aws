"""Advisor API (spec Section 3). POST /accounts/{alias}/advise runs all three
lenses and stores recommendations; GET /accounts/{alias}/recommendations returns
the stored findings."""

from typing import Any, cast

from fastapi import APIRouter, HTTPException
from sqlalchemy import select

from atlas.ai.advisor import Advisor, LlmCreateClient
from atlas.ai.budget import DailyBudgetExceededError, TokenLedger
from atlas.ai.pricing import PricingService
from atlas.api.deps import DbSession
from atlas.api.routes.chat import _anthropic_client
from atlas.api.routes.pricing import _client as _pricing_client
from atlas.config import get_settings
from atlas.core.registry import AccountRegistry
from atlas.db.models import RecommendationRow

router = APIRouter(tags=["advisor"])

# strict-JSON recommendation arrays are small; well under the SDK's ~10-min
# non-streaming ceiling that a large max_tokens would trip.
ADVISOR_MAX_TOKENS = 4096


@router.post("/accounts/{alias}/advise")
async def advise(alias: str, db: DbSession) -> dict[str, Any]:
    settings = get_settings()
    if not settings.anthropic_api_key:
        raise HTTPException(status_code=503, detail="AI layer not configured")
    await AccountRegistry(db).get(alias)  # 404 on unknown alias
    try:
        await TokenLedger(db).check_daily_budget(settings.ai_daily_token_budget)
    except DailyBudgetExceededError as err:
        raise HTTPException(
            status_code=429,
            detail=f"daily AI token budget exhausted ({err.spent}/{err.budget})",
        ) from err

    advisor = Advisor(
        db,
        # AsyncAnthropic satisfies both the streaming (chat) and create
        # (advisor) protocols at runtime; cast at the boundary, mirroring
        # chat.py's factory-level ignore
        cast(LlmCreateClient, _anthropic_client(settings.anthropic_api_key)),
        PricingService(db, _pricing_client),
        model=settings.ai_model,
        # per-lens JSON output is small; a modest cap keeps the non-streaming
        # create() under the SDK's long-request guard.
        max_tokens_per_turn=ADVISOR_MAX_TOKENS,
    )
    return await advisor.advise(alias)


@router.get("/accounts/{alias}/recommendations")
async def get_recommendations(alias: str, db: DbSession) -> dict[str, Any]:
    await AccountRegistry(db).get(alias)
    rows = (
        await db.scalars(
            select(RecommendationRow)
            .where(RecommendationRow.account_alias == alias)
            .order_by(RecommendationRow.lens, RecommendationRow.created_at.desc())
        )
    ).all()
    items = [
        {**r.payload, "lens": r.lens, "first_seen": r.first_seen.isoformat(),
         "collection_id": r.collection_id}
        for r in rows
    ]
    return {"account": alias, "count": len(items), "recommendations": items}
