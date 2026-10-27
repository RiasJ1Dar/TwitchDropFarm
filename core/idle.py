"""Обрані канали для простою; цей компонент не володіє сесією перегляду."""

from __future__ import annotations

import logging
import re
from time import monotonic

from core import protocol
from core.channels import Backend, Channel, Stream

log = logging.getLogger("TwitchDrops")
IDLE_REFRESH_SECONDS = 60.0
MAX_IDLE_CHANNELS = 20


def normalize_channels(value: str | list[str]) -> list[str]:
    values = re.split(r"[\s,;]+", value) if isinstance(value, str) else value
    found: list[str] = []
    for item in values:
        login = item.strip().lower()
        if not login:
            continue
        if not re.fullmatch(r"[a-z0-9_]{1,25}", login):
            raise ValueError("channel")
        if login not in found:
            found.append(login)
    if len(found) > MAX_IDLE_CHANNELS:
        raise ValueError("limit")
    return found


class IdleChannels:
    def __init__(self, backend: Backend) -> None:
        self.backend = backend
        self.channels: dict[int, Channel] = {}
        self._logins: tuple[str, ...] = ()
        self._refreshed = float("-inf")

    def invalidate(self) -> None:
        self._refreshed = float("-inf")

    async def refresh(self, logins: list[str], *, now: float | None = None) -> list[Channel]:
        wanted = tuple(normalize_channels(logins))
        clock = monotonic() if now is None else now
        if wanted == self._logins and clock - self._refreshed < IDLE_REFRESH_SECONDS:
            return list(self.channels.values())
        previous = {channel.login: channel for channel in self.channels.values()}
        fresh: dict[int, Channel] = {}
        for login in wanted:
            answer = await self.backend.graphql(protocol.STREAM_INFO(channel=login))
            body = answer["data"]["user"]
            if body is None:
                log.warning("Каналу простою %s не існує", login)
                continue
            channel = previous.get(login) or Channel(
                self.backend,
                channel_id=int(body["id"]),
                login=login,
                title=body["displayName"],
            )
            channel.stream = (
                Stream.from_channel_query(body, assume_drops=False) if body["stream"] else None
            )
            fresh[channel.id] = channel
        for channel in self.channels.values():
            if channel.id not in fresh:
                channel.forget()
        self.channels = fresh
        self._logins, self._refreshed = wanted, clock
        return list(fresh.values())

    def clear(self) -> None:
        for channel in self.channels.values():
            channel.forget()
        self.channels.clear()
        self._logins = ()
        self.invalidate()
