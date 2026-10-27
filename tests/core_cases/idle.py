"""Простій використовує одну HLS-сесію, не створюючи хвилин дропів."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from core import watch_session as session_module
from core.config import Stage
from core.events import Command, CommandType
from core.idle import IdleChannels, normalize_channels
from core.toolbox import Game
from tests.core_cases.channels import Candidate
from tests.core_cases.support import check, miner


def idle_checks() -> None:
    check(
        "простій: логіни нормалізовано зі збереженням пріоритету",
        normalize_channels("ABC,def;abc  G_H") == ["abc", "def", "g_h"],
    )
    for bad in ("a/b", "a" * 26, ",".join(f"c{i}" for i in range(21))):
        try:
            normalize_channels(bad)
        except ValueError:
            check("простій: некоректний список відхилено", True)
        else:
            check("простій: некоректний список відхилено", False)

    async def run():
        queries = []

        async def graphql(payload):
            queries.append(payload)
            return {"data": {"user": None}}

        cache = IdleChannels(SimpleNamespace(graphql=graphql))
        await cache.refresh(["abc"], now=0)
        await cache.refresh(["abc"], now=59)
        check("простій: API не опитується частіше хвилини", len(queries) == 1)
        await cache.refresh(["abc"], now=60)
        check("простій: кеш оновлюється через хвилину", len(queries) == 2)
        await cache.refresh(["def"], now=61)
        check("простій: зміна списку скидає кеш", len(queries) == 3)
        cache.invalidate()
        await cache.refresh(["def"], now=62)
        check("простій: ручне скидання діє одразу", len(queries) == 4)
        twitch = miner()
        twitch.settings.idle_enabled, twitch.settings.idle_channels = True, ["abc"]
        game = Game({"id": "1", "name": "Game"})
        idle, farm = Candidate(1, game), Candidate(2, game)

        async def channels(_):
            return [idle]

        twitch.idle_channels.refresh = channels
        twitch._stage = Stage.FIND_IDLE_CHANNELS
        await twitch._pick_idle_channel()
        check(
            "простій: активується один обраний канал",
            twitch.idle_viewing and twitch.current_channel is idle,
        )
        delivered, confirmed = [], []

        async def report():
            delivered.append(1)
            return True

        async def confirm(*_):
            confirmed.append(1)

        idle.report_watching = report
        twitch.watch_session.hooks = replace(twitch.watch_session.hooks, confirm=confirm)
        with (
            patch.object(session_module, "PROGRESS_GRACE", timedelta(0)),
            patch.object(session_module, "WATCH_PERIOD", timedelta(0)),
        ):
            await twitch.watch_session._tick(idle, twitch.watch_session._generation)
        check("простій: HLS доставляється", delivered == [1])
        check("простій: CURRENT_DROP і хвилини не запитуються", not confirmed)
        twitch.watch(farm, announce=False)
        check(
            "простій: перехід до дропів вимикає режим простою",
            not twitch.idle_viewing and twitch.current_channel is farm,
        )
        twitch._apply(Command(CommandType.PAUSE))
        twitch._stage = Stage.FIND_IDLE_CHANNELS
        await twitch._pick_idle_channel()
        check("простій: ручна пауза не дозволяє почати перегляд", not twitch.watching.filled)
        twitch._paused = False
        twitch._schedule_blocked = True
        twitch._stage = Stage.FIND_IDLE_CHANNELS
        await twitch._pick_idle_channel()
        check("простій: розклад не дозволяє почати перегляд", not twitch.watching.filled)
        twitch._schedule_blocked = False
        twitch._stage = Stage.FIND_IDLE_CHANNELS

        async def changed(_):
            twitch.settings.idle_enabled = False
            return [idle]

        twitch.idle_channels.refresh = changed
        await twitch._pick_idle_channel()
        check("простій: вимкнення під час API-запиту не вмикає канал", not twitch.watching.filled)

    asyncio.run(run())
