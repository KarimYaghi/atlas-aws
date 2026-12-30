"""Chat orchestration + SSE endpoint (spec 2.4), mocked Anthropic client."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from atlas.ai.chat import ChatRequest, stream_chat
from atlas.config import Settings, get_settings
from atlas.db import engine as engine_module
from atlas.db.models import ChatMessageRow, TokenUsageRow
from tests.conftest import NOW
from tests.test_agent import FakeClient, final, text, tool
from tests.test_tools import _reachable_graph, _seed

TOKEN = "test-token-123"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


def _settings(**over: object) -> Settings:
    base = dict(
        anthropic_api_key="sk-test", ai_model="m", ai_max_iterations=15,
        ai_max_tokens_per_request=60_000, ai_daily_token_budget=2_000_000,
        ai_max_tokens_per_turn=2000,
    )
    base.update(over)
    return Settings(**base)  # type: ignore[arg-type]


def _search_then_answer() -> FakeClient:
    return FakeClient([
        (["checking"], final("tool_use", [
            text("checking"), tool("t1", "search_resources", {"state": "stopped"}),
        ])),
        (["web-1 is stopped"], final("end_turn", [text("web-1 is stopped")])),
    ])


# --- stream_chat orchestration ----------------------------------------------


async def test_stream_persists_and_records(
    db_sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    async with db_sessionmaker() as db:
        fx = _reachable_graph()
        fx.g.nodes[fx.instance_id("db")]["state"] = "stopped"
        await _seed(db, fx)

    req = ChatRequest(message="which instances are stopped?", account_scope="acme")
    events = [
        e async for e in stream_chat(
            db_sessionmaker, _search_then_answer(), None, _settings(), req
        )
    ]
    kinds = [e["event"] for e in events]
    assert kinds[0] == "session"
    assert "tool_started" in kinds and "tool_finished" in kinds
    assert kinds[-1] == "done"
    session_id = events[0]["data"]["session_id"]

    async with db_sessionmaker() as db:
        msgs = (await db.scalars(
            select(ChatMessageRow).where(ChatMessageRow.session_id == session_id)
        )).all()
        # user → assistant(tool_use) → user(tool_result) → assistant(answer)
        assert [m.role for m in msgs] == ["user", "assistant", "user", "assistant"]
        spent = await db.scalar(
            select(func.coalesce(func.sum(
                TokenUsageRow.input_tokens + TokenUsageRow.output_tokens), 0))
        )
        assert spent and spent > 0


async def test_stream_continues_session(
    db_sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    async with db_sessionmaker() as db:
        await _seed(db, _reachable_graph())

    turns = FakeClient([(["hi there"], final("end_turn", [text("hi there")]))])
    req1 = ChatRequest(message="hello", account_scope="acme")
    first = [e async for e in stream_chat(db_sessionmaker, turns, None, _settings(), req1)]
    sid = first[0]["data"]["session_id"]

    turns2 = FakeClient([(["again"], final("end_turn", [text("again")]))])
    _ = [
        e async for e in stream_chat(
            db_sessionmaker, turns2, None, _settings(),
            ChatRequest(session_id=sid, message="again?", account_scope="acme"),
        )
    ]
    async with db_sessionmaker() as db:
        count = await db.scalar(
            select(func.count()).select_from(ChatMessageRow).where(
                ChatMessageRow.session_id == sid)
        )
        assert count == 4  # two user + two assistant turns


# --- API ---------------------------------------------------------------------


@pytest.fixture
async def client(
    db_sessionmaker: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[AsyncClient]:
    monkeypatch.setenv("ATLAS_API_TOKEN", TOKEN)
    monkeypatch.setenv("ATLAS_ANTHROPIC_API_KEY", "sk-test")
    get_settings.cache_clear()
    engine_module.set_session_factory(db_sessionmaker)
    from atlas.api.main import create_app

    transport = ASGITransport(app=create_app())
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
    get_settings.cache_clear()


async def test_chat_endpoint_streams(
    client: AsyncClient, db_sessionmaker: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with db_sessionmaker() as db:
        fx = _reachable_graph()
        fx.g.nodes[fx.instance_id("db")]["name"] = "web-1"
        fx.g.nodes[fx.instance_id("db")]["state"] = "stopped"
        await _seed(db, fx)
    from atlas.api.routes import chat as chat_route

    monkeypatch.setattr(chat_route, "_anthropic_client", lambda key: _search_then_answer())
    resp = await client.post(
        "/api/v1/chat",
        json={"message": "which instances are stopped?", "account_scope": "acme"},
        headers=AUTH,
    )
    assert resp.status_code == 200
    body = resp.text
    assert "event: tool_started" in body
    assert "search_resources" in body
    assert "event: done" in body
    assert "web-1 is stopped" in body


async def test_chat_503_without_key(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ATLAS_ANTHROPIC_API_KEY", "")
    get_settings.cache_clear()
    resp = await client.post("/api/v1/chat", json={"message": "hi"}, headers=AUTH)
    assert resp.status_code == 503


async def test_chat_429_over_budget(
    client: AsyncClient, db_sessionmaker: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ATLAS_AI_DAILY_TOKEN_BUDGET", "100")
    get_settings.cache_clear()
    day = datetime.now(UTC).strftime("%Y-%m-%d")
    async with db_sessionmaker() as db:
        db.add(TokenUsageRow(id="u1", day=day, feature="chat",
                             input_tokens=200, output_tokens=0, created_at=NOW))
        await db.commit()
    resp = await client.post("/api/v1/chat", json={"message": "hi"}, headers=AUTH)
    assert resp.status_code == 429
