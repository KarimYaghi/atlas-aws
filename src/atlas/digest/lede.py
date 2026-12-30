"""Optional AI lede for the digest (Phase 6 spec 6.2).

OFF by default (`ATLAS_DIGEST_AI_SUMMARY=false`) and it should stay off for
anything client-facing: an unattended message going out at 07:00 with nobody
to catch a mistake is the wrong place for generative text.

When enabled, the model summarizes the ALREADY-COMPUTED Digest object — never
raw graph data — so the hallucination surface is the wording of a sentence
whose contents are already verified. Failure never blocks the digest.
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from atlas.ai.budget import TokenLedger
from atlas.config import get_settings
from atlas.digest.build import Digest
from atlas.logging import get_logger

log = get_logger(__name__)

_PROMPT = (
    "You are writing the two-sentence lede for an AWS operations digest. Below "
    "is the digest's ALREADY-VERIFIED content as JSON. Summarize the most "
    "important finding(s) in at most two plain sentences. State only facts "
    "present in the JSON — no advice, no speculation, no numbers that are not "
    "in it. If it is quiet, say so in one sentence.\n\n"
)


async def generate_lede(db: AsyncSession, digest: Digest) -> str | None:
    settings = get_settings()
    if not settings.digest_ai_summary or not settings.anthropic_api_key:
        return None
    try:
        import anthropic

        client = anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key)
        response = await client.messages.create(
            model=settings.ai_model,
            max_tokens=200,
            messages=[
                {
                    "role": "user",
                    "content": _PROMPT + digest.model_dump_json(exclude={"lede"}),
                }
            ],
        )
        await TokenLedger(db).record(
            "digest", response.usage.input_tokens, response.usage.output_tokens
        )
        parts = [block.text for block in response.content if block.type == "text"]
        text = " ".join(parts).strip()
        return text or None
    except Exception as err:  # any failure here must not block the digest
        log.warning("digest_lede_failed", error=str(err))
        return None
