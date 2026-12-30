"""Agent core — a manual Anthropic tool-use loop over the graph (spec 2.1).

Raw SDK, no framework. Each turn streams text, then if the model asked for tools
we run them, append the results, and loop. The loop is bounded three ways: a
per-turn `max_tokens`, a per-request cap on input+output summed across the loop
(exceeded → finish with a "budget exhausted" note), and the iteration cap. Tool
results over 20k chars are truncated so one fat call can't blow the budget.

`run()` is an async generator of `AgentEvent`s so the chat endpoint can stream
them straight to SSE; the final `done` event carries the usage and the full
message history for persistence.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Protocol

MAX_TOOL_RESULT_CHARS = 20_000
TRUNCATION_MARKER = "\n[truncated — refine your query]"

# executes a tool by (name, input) and returns its string result
ToolRunner = Callable[[str, dict[str, Any]], Awaitable[str]]


@dataclass
class AgentEvent:
    type: str  # text_delta | tool_started | tool_finished | done | error
    text: str | None = None
    tool: str | None = None
    input_summary: str | None = None
    result_summary: str | None = None
    reason: str | None = None  # for done: end_turn | budget_exhausted | iteration_cap
    usage: dict[str, int] | None = None
    messages: list[dict[str, Any]] | None = None  # full history, for persistence


# --- minimal LLM streaming surface (the anthropic AsyncAnthropic shape) ------


class _Stream(Protocol):
    @property
    def text_stream(self) -> AsyncIterator[str]: ...
    async def get_final_message(self) -> Any: ...


class _StreamManager(Protocol):
    async def __aenter__(self) -> _Stream: ...
    async def __aexit__(self, *exc: Any) -> Any: ...


class _Messages(Protocol):
    def stream(self, **kwargs: Any) -> _StreamManager: ...


class LlmClient(Protocol):
    @property
    def messages(self) -> _Messages: ...


@dataclass
class AgentConfig:
    model: str
    max_tokens_per_turn: int
    max_tokens_per_request: int
    max_iterations: int


@dataclass
class _Usage:
    input_tokens: int = 0
    output_tokens: int = 0

    @property
    def total(self) -> int:
        return self.input_tokens + self.output_tokens


class Agent:
    def __init__(
        self,
        client: LlmClient,
        system: str,
        tools: list[dict[str, Any]],
        tool_runner: ToolRunner,
        config: AgentConfig,
    ) -> None:
        self._client = client
        self._system = system
        self._tools = tools
        self._run_tool = tool_runner
        self._cfg = config

    async def run(self, messages: list[dict[str, Any]]) -> AsyncIterator[AgentEvent]:
        history = list(messages)
        usage = _Usage()

        for _iteration in range(self._cfg.max_iterations):
            if usage.total >= self._cfg.max_tokens_per_request:
                note = "I hit this request's token budget — here's what I found so far."
                yield AgentEvent(type="text_delta", text=f"\n\n{note}")
                yield self._done("budget_exhausted", usage, history)
                return

            final = None
            async with self._client.messages.stream(
                model=self._cfg.model,
                max_tokens=self._cfg.max_tokens_per_turn,
                system=self._system,
                messages=history,
                tools=self._tools,
            ) as stream:
                async for text in stream.text_stream:
                    if text:
                        yield AgentEvent(type="text_delta", text=text)
                final = await stream.get_final_message()

            usage.input_tokens += int(final.usage.input_tokens or 0)
            usage.output_tokens += int(final.usage.output_tokens or 0)

            assistant_blocks, tool_uses = _split_content(final.content)
            history.append({"role": "assistant", "content": assistant_blocks})

            if final.stop_reason != "tool_use" or not tool_uses:
                yield self._done("end_turn", usage, history)
                return

            tool_results: list[dict[str, Any]] = []
            for block in tool_uses:
                yield AgentEvent(
                    type="tool_started",
                    tool=block["name"],
                    input_summary=_summarize_input(block["input"]),
                )
                result = await self._safe_run(block["name"], block["input"])
                result = _truncate(result)
                tool_results.append(
                    {"type": "tool_result", "tool_use_id": block["id"], "content": result}
                )
                yield AgentEvent(
                    type="tool_finished",
                    tool=block["name"],
                    result_summary=_summarize_result(result),
                )
            history.append({"role": "user", "content": tool_results})

        yield self._done("iteration_cap", usage, history)

    async def _safe_run(self, name: str, tool_input: dict[str, Any]) -> str:
        try:
            return await self._run_tool(name, tool_input)
        except Exception as err:  # a tool error must not sink the loop
            return f"tool error: {err}"

    def _done(self, reason: str, usage: _Usage, history: list[dict[str, Any]]) -> AgentEvent:
        return AgentEvent(
            type="done",
            reason=reason,
            usage={"input_tokens": usage.input_tokens, "output_tokens": usage.output_tokens},
            messages=history,
        )


# --- helpers ----------------------------------------------------------------


def _split_content(content: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Normalize the assistant message into JSON-safe blocks (for persistence and
    replay) and pull out the tool_use blocks to execute."""
    blocks: list[dict[str, Any]] = []
    tool_uses: list[dict[str, Any]] = []
    for item in content:
        btype = _attr(item, "type")
        if btype == "text":
            blocks.append({"type": "text", "text": _attr(item, "text") or ""})
        elif btype == "tool_use":
            tu = {
                "type": "tool_use",
                "id": _attr(item, "id"),
                "name": _attr(item, "name"),
                "input": _attr(item, "input") or {},
            }
            blocks.append(tu)
            tool_uses.append(tu)
    return blocks, tool_uses


def _attr(obj: Any, name: str) -> Any:
    if isinstance(obj, dict):
        return obj.get(name)
    return getattr(obj, name, None)


def _truncate(text: str) -> str:
    if len(text) <= MAX_TOOL_RESULT_CHARS:
        return text
    return text[:MAX_TOOL_RESULT_CHARS] + TRUNCATION_MARKER


def _summarize_input(tool_input: dict[str, Any]) -> str:
    parts = [f"{k}={v}" for k, v in list(tool_input.items())[:4] if v not in (None, "", [])]
    return ", ".join(str(p) for p in parts)


def _summarize_result(result: str) -> str:
    import json

    try:
        parsed = json.loads(result)
    except (json.JSONDecodeError, ValueError):
        return f"{len(result)} chars"
    if isinstance(parsed, list):
        return f"{len(parsed)} results"
    if isinstance(parsed, dict):
        for key in ("total", "count", "verdict", "resources"):
            if key in parsed:
                val = parsed[key]
                return f"{key}: {len(val) if isinstance(val, list) else val}"
    return f"{len(result)} chars"
