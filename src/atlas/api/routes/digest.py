"""Digest API (Phase 6 spec 6.3). POST /digest/run mirrors `atlas digest`."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from atlas.api.deps import DbSession
from atlas.api.routes.diff import parse_since
from atlas.digest.build import DigestBuilder
from atlas.digest.lede import generate_lede
from atlas.digest.render import render_digest
from atlas.digest.telegram import (
    TelegramDeliveryError,
    TelegramNotConfiguredError,
    send_digest,
)

router = APIRouter(tags=["digest"])


class DigestRunRequest(BaseModel):
    accounts: list[str] = Field(default_factory=list)  # empty = all enabled
    since: str = "24h"
    send: bool = False


@router.post("/digest/run")
async def run_digest(request: DigestRunRequest, db: DbSession) -> dict[str, Any]:
    digest = await DigestBuilder(db).build(
        since=parse_since(request.since), accounts=request.accounts or None
    )
    digest.lede = await generate_lede(db, digest)
    text = render_digest(digest)
    sent_chunks = 0
    if request.send:
        try:
            sent_chunks = await send_digest(text)
        except TelegramNotConfiguredError as err:
            raise HTTPException(503, str(err)) from err
        except TelegramDeliveryError as err:
            raise HTTPException(502, str(err)) from err
    return {
        "digest": digest.model_dump(mode="json"),
        "text": text,
        "sent_chunks": sent_chunks,
    }
