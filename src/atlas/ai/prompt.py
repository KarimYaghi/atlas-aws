"""System prompt assembly (spec 2.2). The static template lives in
prompts/system.md (versioned in git); the account registry is injected per
request so the model knows which accounts it can see and how fresh each is."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession

from atlas.core.graph import GraphStore
from atlas.core.registry import AccountRegistry

_TEMPLATE = (Path(__file__).parent / "prompts" / "system.md").read_text(encoding="utf-8")


async def build_system_prompt(db: AsyncSession) -> str:
    registry = AccountRegistry(db)
    store = GraphStore(db)
    accounts = await registry.list()
    lines: list[str] = []
    for account in accounts:
        run = await store.latest_collection(account.alias)
        when = (
            run.finished_at.isoformat()
            if run and run.finished_at
            else (run.started_at.isoformat() if run else "never collected")
        )
        client = f" ({account.client_name})" if account.client_name else ""
        lines.append(
            f"- **{account.alias}**{client} — account {account.account_id}, "
            f"last collected {when}"
        )
    registry_block = "\n".join(lines) if lines else "- (no accounts registered yet)"
    return _TEMPLATE.format(accounts=registry_block)
