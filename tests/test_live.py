"""Live smoke test (spec acceptance #7): one real Anthropic API round-trip.

Deselected by default via addopts `-m "not live"` — CI never hits the API.
Run locally with:  uv run pytest -m live -q
Skips (rather than fails) when ATLAS_ANTHROPIC_API_KEY is not configured.
Spend is capped tight: max 300 output tokens/turn, 3 iterations.
"""

from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from atlas.ai.agent import Agent, AgentConfig, AgentEvent
from atlas.ai.prompt import build_system_prompt
from atlas.ai.tools import ToolBox
from atlas.config import get_settings

pytestmark = pytest.mark.live


def _api_key() -> str:
    get_settings.cache_clear()  # other tests may have cached patched settings
    return get_settings().anthropic_api_key


async def test_agent_live_round_trip(db_session: AsyncSession) -> None:
    key = _api_key()
    if not key:
        pytest.skip("ATLAS_ANTHROPIC_API_KEY not set")
    from anthropic import AsyncAnthropic

    settings = get_settings()
    system = await build_system_prompt(db_session)
    box = ToolBox(db_session)  # empty graph — tools work but find nothing
    agent = Agent(
        AsyncAnthropic(api_key=key),
        system,
        box.schemas(),
        box.run,
        AgentConfig(
            model=settings.ai_model,
            max_tokens_per_turn=300,
            max_tokens_per_request=5_000,
            max_iterations=3,
        ),
    )

    events: list[AgentEvent] = []
    async for event in agent.run(
        [{"role": "user", "content": "Reply with the single word: pong. Do not use any tools."}]
    ):
        events.append(event)

    done = [e for e in events if e.type == "done"]
    assert len(done) == 1, f"expected one done event, got {[e.type for e in events]}"
    assert done[0].reason == "end_turn"
    assert done[0].usage and done[0].usage.get("output_tokens", 0) > 0

    text = "".join(e.text or "" for e in events if e.type == "text_delta")
    assert "pong" in text.lower()
