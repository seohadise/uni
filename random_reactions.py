"""Non-blocking, rate-conscious reactions to incoming user messages.

Uses the official Telegram Bot API without touching imported user sessions.
No secret tokens, user messages, or raw request URLs are ever logged.
"""

from __future__ import annotations

import asyncio
from collections import OrderedDict
import logging
import os
import random
import time
from typing import Any

import httpx


DEFAULT_REACTIONS = (
    "👍", "❤️", "🔥", "👏", "😁", "🎉", "🤩", "🥰", "😍", "🙏", "💯", "😎",
)


def should_react_to_user_message(event: Any) -> bool:
    """Ignore channels, outgoing updates, service messages and non-user senders."""
    if not (bool(getattr(event, "is_private", False)) or bool(getattr(event, "is_group", False))):
        return False
    if bool(getattr(event, "out", False)):
        return False
    try:
        if int(getattr(event, "sender_id", 0)) <= 0:
            return False
        if int(getattr(event, "chat_id", 0)) == 0 or int(getattr(event, "id", 0)) <= 0:
            return False
    except (TypeError, ValueError):
        return False
    message = getattr(event, "message", None)
    if message is not None and getattr(message, "action", None) is not None:
        return False
    sender = getattr(event, "sender", None)
    if sender is not None and bool(getattr(sender, "bot", False)):
        return False
    return True


class RandomReactionService:
    def __init__(
        self,
        token: str,
        *,
        logger: logging.Logger | None = None,
        reactions: tuple[str, ...] | None = None,
        workers: int = 2,
        max_pending: int = 2000,
    ) -> None:
        self._token = str(token or "").strip()
        self._logger = logger or logging.getLogger("random_reactions")
        self._reactions = tuple(reactions or DEFAULT_REACTIONS)
        self._workers = max(1, min(4, int(workers)))
        self._queue: asyncio.Queue[tuple[int, int, str]] = asyncio.Queue(maxsize=max(1, max_pending))
        self._seen: OrderedDict[tuple[int, int], float] = OrderedDict()
        self._seen_ttl = 20 * 60
        self._max_seen = max(1000, max_pending * 2)
        self._url = f"https://api.telegram.org/bot{self._token}/setMessageReaction"
        self._rate_limit_until = 0.0

    def submit(self, chat_id: int, message_id: int) -> bool:
        """Schedule immediately, without awaiting network or delaying bot handlers."""
        if not self._token:
            return False
        key = (int(chat_id), int(message_id))
        now = time.monotonic()
        if key in self._seen and now - self._seen[key] < self._seen_ttl:
            return False
        if self._queue.full():
            self._logger.warning("Auto-reaction queue full; skipped a message")
            return False
        # Cap memory even if a lot of unique messages arrive.
        while self._seen and (len(self._seen) >= self._max_seen or
                              now - next(iter(self._seen.values())) > self._seen_ttl):
            self._seen.popitem(last=False)
        self._queue.put_nowait((key[0], key[1], random.choice(self._reactions)))
        self._seen[key] = now
        return True

    async def _request(self, client: httpx.AsyncClient, chat_id: int, message_id: int,
                       emoji: str) -> tuple[bool, int, str, int]:
        try:
            response = await client.post(
                self._url,
                json={
                    "chat_id": chat_id,
                    "message_id": message_id,
                    "reaction": [{"type": "emoji", "emoji": emoji}],
                    "is_big": False,
                },
            )
            try:
                body = response.json()
            except (ValueError, TypeError):
                return False, response.status_code, "BAD_RESPONSE", 0
            if not isinstance(body, dict):
                return False, response.status_code, "BAD_RESPONSE", 0
            if response.status_code == 200 and body.get("ok") is True:
                return True, 200, "", 0
            code = int(body.get("error_code") or response.status_code)
            # Error descriptions only, never log URLs (which include the bot token).
            description = str(body.get("description") or "UNKNOWN_REACTION_ERROR")[:200]
            params = body.get("parameters") or {}
            retry = int(params.get("retry_after") or 0) if isinstance(params, dict) else 0
            return False, code, description, retry
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            return False, 0, type(exc).__name__, 0

    async def _send_one(self, client: httpx.AsyncClient, chat_id: int,
                        message_id: int, emoji: str) -> bool:
        gap = self._rate_limit_until - time.monotonic()
        if gap > 0:
            await asyncio.sleep(gap)

        ok, code, description, retry_after = await self._request(client, chat_id, message_id, emoji)
        if ok:
            return True

        if code == 429:
            # Rate limits are Telegram-side. Retry once when a short cooldown is feasible.
            self._rate_limit_until = max(self._rate_limit_until, time.monotonic() + max(1, retry_after))
            if 0 < retry_after <= 30:
                await asyncio.sleep(retry_after)
                ok, code, description, _ = await self._request(client, chat_id, message_id, emoji)
                if ok:
                    return True
        elif code == 400 and emoji != "👍" and any(
            x in description.lower()
            for x in ("reaction_invalid", "reaction_not_allowed", "reaction not allowed")
        ):
            ok, code, description, _ = await self._request(client, chat_id, message_id, "👍")
            if ok:
                return True

        # Unsupported reactions and permission errors must never affect bot processing.
        self._logger.debug("Auto-reaction skipped: status=%s reason=%s", code, description)
        return False

    async def _worker(self, client: httpx.AsyncClient) -> None:
        while True:
            chat_id, message_id, emoji = await self._queue.get()
            try:
                await self._send_one(client, chat_id, message_id, emoji)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._logger.warning("Auto-reaction worker failed (%s)", type(exc).__name__)
            finally:
                self._queue.task_done()

    async def run(self) -> None:
        if not self._token:
            self._logger.warning("Auto-reaction disabled: missing bot token")
            return
        async with httpx.AsyncClient(timeout=10, limits=httpx.Limits(max_connections=4)) as client:
            tasks = [asyncio.create_task(self._worker(client)) for _ in range(self._workers)]
            try:
                await asyncio.gather(*tasks)
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)


def reactions_enabled() -> bool:
    return os.getenv("AUTO_REACT_ENABLED", "1").strip().lower() not in {"0", "false", "off", "no"}
