"""Telegram delivery (Phase 6 spec 6.3).

Sends ONLY to the configured chat id — a bot that will talk to any chat that
messages it is a data leak. Messages over 4096 characters are chunked on
section boundaries by the renderer before they reach here.
"""

from __future__ import annotations

import asyncio
import json
import urllib.error
import urllib.request

from atlas.config import get_settings
from atlas.digest.render import chunk_message
from atlas.logging import get_logger

log = get_logger(__name__)


class TelegramNotConfiguredError(Exception):
    pass


class TelegramDeliveryError(Exception):
    pass


def _post_sync(token: str, chat_id: str, text: str) -> None:
    request = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendMessage",
        data=json.dumps(
            {"chat_id": chat_id, "text": text, "disable_web_page_preview": True}
        ).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            body = json.loads(response.read().decode())
    except (urllib.error.URLError, TimeoutError) as err:
        raise TelegramDeliveryError(f"telegram send failed: {err}") from err
    if not body.get("ok"):
        raise TelegramDeliveryError(f"telegram API rejected the message: {body}")


async def send_digest(text: str) -> int:
    """Send the rendered digest; returns the number of chunks sent."""
    settings = get_settings()
    if not settings.telegram_bot_token or not settings.telegram_chat_id:
        raise TelegramNotConfiguredError(
            "set ATLAS_TELEGRAM_BOT_TOKEN and ATLAS_TELEGRAM_CHAT_ID to send digests"
        )
    chunks = chunk_message(text)
    for chunk in chunks:
        await asyncio.to_thread(
            _post_sync, settings.telegram_bot_token, settings.telegram_chat_id, chunk
        )
    log.info("digest_sent", chunks=len(chunks), chars=len(text))
    return len(chunks)
