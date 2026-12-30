"""Agent loop + budget guards (spec 2.1), driven by a mocked Anthropic client.

No live API — the fake scripts tool-use sequences, matching acceptance #7.
"""

from __future__ import annotations

from types import SimpleNamespace as NS
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from atlas.ai.agent import Agent, AgentConfig, AgentEvent
from atlas.ai.budget import DailyBudgetExceededError, TokenLedger

# --- fake streaming client (the AsyncAnthropic shape the agent depends on) ----


def text(t: str) -> NS:
    return NS(type="text", text=t)


def tool(tool_id: str, name: str, inp: dict[str, Any]) -> NS:
    return NS(type="tool_use", id=tool_id, name=name, input=inp)


def final(stop: str, content: list[NS], itok: int = 10, otok: int = 20) -> NS:
    return NS(stop_reason=stop, content=content, usage=NS(input_tokens=itok, output_tokens=otok))


class FakeStream:
    def __init__(self, chunks: list[str], msg: NS) -> None:
        self._chunks = chunks
        self._final = msg

    async def __aenter__(self) -> FakeStream:
        return self

    async def __aexit__(self, *exc: Any) -> bool:
        return False

    @property
    def text_stream(self) -> Any:
        chunks = self._chunks

        async def gen() -> Any:
            for c in chunks:
                yield c

        return gen()

    async def get_final_message(self) -> NS:
        return self._final


class FakeMessages:
    def __init__(self, turns: list[tuple[list[str], NS]]) -> None:
        self._turns = turns
        self.calls = 0

    def stream(self, **kwargs: Any) -> FakeStream:
        chunks, msg = self._turns[self.calls]
        self.calls += 1
        return FakeStream(chunks, msg)


class FakeClient:
    def __init__(self, turns: list[tuple[list[str], NS]]) -> None:
        self.messages = FakeMessages(turns)


def _config(**over: Any) -> AgentConfig:
    base = dict(
        model="m", max_tokens_per_turn=2000, max_tokens_per_request=60_000, max_iterations=15
    )
    base.update(over)
    return AgentConfig(**base)  # type: ignore[arg-type]


async def _collect(agent: Agent, messages: list[dict[str, Any]]) -> list[AgentEvent]:
    return [e async for e in agent.run(messages)]


async def _noop_tool(name: str, inp: dict[str, Any]) -> str:
    return "{}"


# --- loop behavior -----------------------------------------------------------


async def test_plain_answer_no_tools() -> None:
    client = FakeClient([(["Hello ", "world"], final("end_turn", [text("Hello world")]))])
    agent = Agent(client, "sys", [], _noop_tool, _config())
    events = await _collect(agent, [{"role": "user", "content": "hi"}])
    assert [e.text for e in events if e.type == "text_delta"] == ["Hello ", "world"]
    done = events[-1]
    assert done.type == "done" and done.reason == "end_turn"
    assert done.usage == {"input_tokens": 10, "output_tokens": 20}


async def test_tool_use_then_answer() -> None:
    turns = [
        (["searching"], final("tool_use", [
            text("searching"), tool("tu1", "search_resources", {"state": "stopped"}),
        ])),
        (["found 3 stopped"], final("end_turn", [text("found 3 stopped")])),
    ]
    seen: list[str] = []

    async def runner(name: str, inp: dict[str, Any]) -> str:
        seen.append(name)
        return '{"total": 3}'

    agent = Agent(FakeClient(turns), "sys", [], runner, _config())
    events = await _collect(agent, [{"role": "user", "content": "which are stopped?"}])
    kinds = [e.type for e in events]
    assert "tool_started" in kinds and "tool_finished" in kinds
    started = next(e for e in events if e.type == "tool_started")
    assert started.tool == "search_resources"
    assert seen == ["search_resources"]
    # history carries assistant tool_use → user tool_result → assistant answer
    history = events[-1].messages
    assert history is not None
    assert history[1]["role"] == "assistant"
    assert history[2]["content"][0]["type"] == "tool_result"


async def test_iteration_cap() -> None:
    loop_turn = (["thinking"], final("tool_use", [tool("t", "search_resources", {})]))
    agent = Agent(FakeClient([loop_turn] * 5), "sys", [], _noop_tool, _config(max_iterations=2))
    events = await _collect(agent, [{"role": "user", "content": "loop"}])
    assert events[-1].reason == "iteration_cap"


async def test_per_request_budget() -> None:
    turns = [(["a"], final("tool_use", [tool("t", "search_resources", {})], itok=40, otok=40))]
    agent = Agent(
        FakeClient(turns * 3), "sys", [], _noop_tool, _config(max_tokens_per_request=50)
    )
    events = await _collect(agent, [{"role": "user", "content": "big"}])
    done = events[-1]
    assert done.type == "done" and done.reason == "budget_exhausted"
    assert any("budget" in (e.text or "") for e in events if e.type == "text_delta")


async def test_tool_error_does_not_crash() -> None:
    turns = [
        (["go"], final("tool_use", [tool("t", "boom", {})])),
        (["recovered"], final("end_turn", [text("recovered")])),
    ]

    async def boom(name: str, inp: dict[str, Any]) -> str:
        raise RuntimeError("kaboom")

    agent = Agent(FakeClient(turns), "sys", [], boom, _config())
    events = await _collect(agent, [{"role": "user", "content": "x"}])
    assert events[-1].reason == "end_turn"
    tool_result = events[-1].messages[2]["content"][0]  # type: ignore[index]
    assert "tool error" in tool_result["content"]


async def test_tool_result_truncated() -> None:
    turns = [
        (["go"], final("tool_use", [tool("t", "big", {})])),
        (["ok"], final("end_turn", [text("ok")])),
    ]

    async def big(name: str, inp: dict[str, Any]) -> str:
        return "x" * 25_000

    agent = Agent(FakeClient(turns), "sys", [], big, _config())
    events = await _collect(agent, [{"role": "user", "content": "x"}])
    tool_result = events[-1].messages[2]["content"][0]["content"]  # type: ignore[index]
    assert tool_result.endswith("[truncated — refine your query]")
    assert len(tool_result) <= 20_000 + len("\n[truncated — refine your query]")


# --- token ledger ------------------------------------------------------------


async def test_ledger_records_and_enforces(db_session: AsyncSession) -> None:
    ledger = TokenLedger(db_session)
    assert await ledger.spent_today() == 0
    await ledger.check_daily_budget(1000)  # no raise
    await ledger.record("chat", 400, 300)
    await ledger.record("advisor", 200, 100)
    assert await ledger.spent_today() == 1000
    with pytest.raises(DailyBudgetExceededError):
        await ledger.check_daily_budget(1000)
