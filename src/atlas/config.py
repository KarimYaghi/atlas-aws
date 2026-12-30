"""Application settings (spec Section 11). All keys env-prefixed ATLAS_."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="ATLAS_", env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    database_url: str = "postgresql+asyncpg://atlas@localhost:5432/atlas"
    external_id: str = ""
    # Phase 5 write role ExternalId — MUST differ from external_id: a leaked
    # read ExternalId must not unlock the write role (spec 5.2)
    enablement_external_id: str = ""
    api_token: str = ""
    default_regions: str = "us-east-1"
    max_workers: int = 8

    # named AWS profile for the Price List / Savings Plans / Spot pricing APIs
    # (base credential, never AssumeRole — spec Section 4). Empty = default chain.
    pricing_profile: str = ""

    # --- AI layer (Phase 4, spec Section 2). All limits config-driven. ---
    anthropic_api_key: str = ""
    ai_model: str = "claude-sonnet-4-6"
    ai_max_iterations: int = 15
    ai_max_tokens_per_request: int = 60_000  # input+output summed across the loop
    ai_daily_token_budget: int = 2_000_000
    ai_max_tokens_per_turn: int = 2000  # max_tokens per LLM call

    # --- Phase 6 ---------------------------------------------------------
    # Telegram digest delivery. The bot sends ONLY to this chat id — a bot
    # that talks to any chat that messages it is a data leak.
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    # Deterministic digest by default, and it should stay that way for
    # anything client-facing: an unattended message going out at 07:00 with
    # nobody to catch a mistake is the wrong place for generative text. When
    # true, an LLM writes a two-sentence lede from the ALREADY-COMPUTED digest
    # (never from raw graph data).
    digest_ai_summary: bool = False
    # collections kept per account by `atlas prune`
    retention_runs: int = 30

    # --- Phase 7 scheduler (compose profile "scheduler") ------------------
    # Opportunistic on a laptop: fires while the lid is open, misses when it
    # is closed. Keep-the-graph-warm, not alerting (PHASE7_SPEC Section 8).
    collect_interval_hours: int = 12
    digest_hour: int = 7  # local hour for `atlas digest --send`

    @property
    def default_region_list(self) -> list[str]:
        return [r.strip() for r in self.default_regions.split(",") if r.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
