"""Chat API (spec 2.4). POST /chat streams SSE — text_delta, tool_started,
tool_finished, done — over the agent tool-use loop. 503 when the AI layer is
unconfigured, 429 when the daily token budget is spent."""

import json
from collections.abc import AsyncIterator
from functools import lru_cache
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse

from atlas.ai.agent import LlmClient
from atlas.ai.budget import DailyBudgetExceededError, TokenLedger
from atlas.ai.chat import ChatRequest, stream_chat
from atlas.api.deps import DbSession
from atlas.api.routes.pricing import _client as _pricing_client
from atlas.config import get_settings
from atlas.db.engine import get_session_factory

router = APIRouter(tags=["chat"])


@lru_cache(maxsize=1)
def _anthropic_client(api_key: str) -> LlmClient:
    from anthropic import AsyncAnthropic

    return AsyncAnthropic(api_key=api_key)  # type: ignore[return-value]


@router.post("/chat")
async def chat(body: ChatRequest, db: DbSession) -> StreamingResponse:
    settings = get_settings()
    if not settings.anthropic_api_key:
        raise HTTPException(status_code=503, detail="AI layer not configured")
    try:
        await TokenLedger(db).check_daily_budget(settings.ai_daily_token_budget)
    except DailyBudgetExceededError as err:
        raise HTTPException(
            status_code=429,
            detail=f"daily AI token budget exhausted ({err.spent}/{err.budget})",
        ) from err

    client = _anthropic_client(settings.anthropic_api_key)

    async def sse() -> AsyncIterator[bytes]:
        async for event in stream_chat(
            get_session_factory(), client, _pricing_client, settings, body
        ):
            yield _format(event["event"], event["data"])

    return StreamingResponse(sse(), media_type="text/event-stream")


def _format(event: str, data: Any) -> bytes:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n".encode()
