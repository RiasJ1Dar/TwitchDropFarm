"""Службовий запис для APK: getChat не забирає команди з getUpdates майнера."""

from __future__ import annotations

import json
import logging
from collections.abc import Awaitable, Callable
from time import time
from typing import Any

MARKER = "TDF_REMOTE_V1 "
log = logging.getLogger("TwitchDrops")


class RemoteDiscovery:
    def __init__(
        self, api: Callable[..., Awaitable[Any]], connection: Callable[[], tuple[str, str]]
    ) -> None:
        self.api = api
        self.connection = connection
        self._published: set[int] = set()
        self._pending: dict[int, int] = {}

    async def publish(self, chat_ids: list[int], *, enabled: bool) -> None:
        url, code = self.connection() if enabled else ("", "")
        targets = {value for value in chat_ids if value > 0} if url and code else set()
        # Відкликати дані також у вилучених із білого списку чатах.
        for chat_id in sorted(targets | self._published | self._pending.keys()):
            active = chat_id in targets
            await self._update(chat_id, url if active else "", code if active else "")

    async def _update(self, chat_id: int, url: str, code: str) -> None:
        me = await self.api("getMe")
        chat = await self.api("getChat", chat_id=chat_id)
        if not isinstance(me, dict) or not isinstance(chat, dict) or chat.get("type") != "private":
            log.warning("APK: не вдалося перевірити приватний службовий чат")
            return
        pinned = chat.get("pinned_message") or {}
        owned = pinned.get("from", {}).get("id") == me.get("id") and str(
            pinned.get("text", "")
        ).startswith(MARKER)
        message_id = pinned.get("message_id") if owned else self._pending.get(chat_id)
        if not url and not message_id:
            self._published.discard(chat_id)
            return
        text = MARKER + json.dumps(
            {"url": url, "code": code, "expires": int(time()) + 120 if url else 0},
            separators=(",", ":"),
        )
        if message_id:
            result = await self.api(
                "editMessageText", chat_id=chat_id, message_id=message_id, text=text
            )
        else:
            result = await self.api(
                "sendMessage", chat_id=chat_id, text=text, disable_notification=True
            )
            if isinstance(result, dict) and result.get("message_id"):
                message_id = result["message_id"]
                self._pending[chat_id] = message_id
        if result and message_id and url and not owned:
            result = await self.api(
                "pinChatMessage", chat_id=chat_id, message_id=message_id, disable_notification=True
            )
        if not result:
            log.warning("APK: службовий запис не оновлено; повтор через 45 секунд")
        elif url:
            self._published.add(chat_id)
            self._pending.pop(chat_id, None)
        else:
            self._published.discard(chat_id)
            self._pending.pop(chat_id, None)
