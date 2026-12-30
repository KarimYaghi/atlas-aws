"""Chat orchestration (spec 2.4). Loads/creates a session, replays its stored
messages, runs the agent, streams SSE-ready events, and persists the new turns
(full block structure) plus the token spend. Runs inside its own DB session so
it survives the streaming response after the request scope closes."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from typing import Any

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from atlas.ai.agent import Agent, AgentConfig, LlmClient
from atlas.ai.budget import TokenLedger
from atlas.ai.pricing import PricingClient
from atlas.ai.prompt import build_system_prompt
from atlas.ai.tools import ToolBox
from atlas.config import Settings
from atlas.db.models import ChatMessageRow, ChatSessionRow


class ChatRequest(BaseModel):
    session_id: str | None = None
    message: str
    account_scope: str | None = None


async def stream_chat(
    session_factory: async_sessionmaker[AsyncSession],
    client: LlmClient,
    pricing_client: PricingClient | None,
    settings: Settings,
    req: ChatRequest,
) -> AsyncIterator[dict[str, Any]]:
    async with session_factory() as db:
        session = await _load_or_create(db, req)
        yield {"event": "session", "data": {"session_id": session.id, "title": session.title}}

        history = await _load_history(db, session.id)
        prior_count = len(history)
        system = await build_system_prompt(db)
        box = ToolBox(db, default_account=req.account_scope, pricing_client=pricing_client)
        agent = Agent(
            client, system, box.schemas(), box.run,
            AgentConfig(
                model=settings.ai_model,
                max_tokens_per_turn=settings.ai_max_tokens_per_turn,
                max_tokens_per_request=settings.ai_max_tokens_per_request,
                max_iterations=settings.ai_max_iterations,
            ),
        )
        user_msg = {"role": "user", "content": [{"type": "text", "text": req.message}]}

        final: Any = None
        async for event in agent.run([*history, user_msg]):
            if event.type == "text_delta":
                yield {"event": "text_delta", "data": {"text": event.text}}
            elif event.type == "tool_started":
                yield {"event": "tool_started",
                       "data": {"tool": event.tool, "input_summary": event.input_summary}}
            elif event.type == "tool_finished":
                yield {"event": "tool_finished",
                       "data": {"tool": event.tool, "result_summary": event.result_summary}}
            elif event.type == "done":
                final = event
                yield {"event": "done", "data": {"reason": event.reason, "usage": event.usage}}

        if final is not None and final.messages is not None:
            await _persist_tail(db, session.id, final.messages[prior_count:])
            usage = final.usage or {}
            await TokenLedger(db).record(
                "chat", int(usage.get("input_tokens", 0)), int(usage.get("output_tokens", 0))
            )


async def _load_or_create(db: AsyncSession, req: ChatRequest) -> ChatSessionRow:
    if req.session_id:
        existing = await db.get(ChatSessionRow, req.session_id)
        if existing is not None:
            return existing
    session = ChatSessionRow(
        id=req.session_id or str(uuid.uuid4()),
        title=_title(req.message),
        account_scope=req.account_scope,
    )
    db.add(session)
    await db.commit()
    return session


async def _load_history(db: AsyncSession, session_id: str) -> list[dict[str, Any]]:
    rows = (
        await db.scalars(
            select(ChatMessageRow)
            .where(ChatMessageRow.session_id == session_id)
            .order_by(ChatMessageRow.created_at, ChatMessageRow.id)
        )
    ).all()
    return [{"role": r.role, "content": r.content} for r in rows]


async def _persist_tail(
    db: AsyncSession, session_id: str, tail: list[dict[str, Any]]
) -> None:
    for msg in tail:
        db.add(
            ChatMessageRow(
                id=str(uuid.uuid4()),
                session_id=session_id,
                role=str(msg.get("role", "assistant")),
                content=msg.get("content", []),
            )
        )
    await db.commit()


def _title(message: str) -> str:
    text = message.strip().replace("\n", " ")
    return text[:60] + ("…" if len(text) > 60 else "")
