"""Дві копії програми на різних комп'ютерах з одним акаунтом Twitch.

Twitch рахує хвилини лише одному переглядові на акаунт. Дві копії, що дивляться
різні канали, не подвоюють фарм, а відбирають його одна в одної — і ззовні це
виглядає як «погано фармить». Файлове блокування тут не допоможе: воно бачить
лише свій комп'ютер.

Спільне в копій одне — бот Telegram. У ньому є опис для кожної мови, і один
такий слот (мова, якою ніхто не користується) править за скриньку: активна
копія лишає там своє ім'я й час. Слот один на всіх, тож останній запис завжди
перемагає — звідси й правило: **фармить та копія, яку запустили останньою**,
решта стає на паузу. Порівнювати годинники двох комп'ютерів для цього не треба.

Виняток — **основний комп'ютер** (галочка в налаштуваннях). Поки він у мережі,
фармить він, хоч би коли запустили другий. Галочка на обох нічого не означає —
обидва не можуть бути головними, — тож діє звичайне правило.
"""
from __future__ import annotations

import asyncio
import json
import logging
import platform
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from time import monotonic, time
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from core.events import TwinSuspected
from core.toolbox import sleep_unless

if TYPE_CHECKING:
    from core.client import MinerClient

log = logging.getLogger("TwitchDrops")

MARKER = "TDF_ACTIVE_V1 "
CHECK_EVERY = 20.0
# Як часто активна копія оновлює свій запис. Рідше за перевірку: читання
# дешеве, а от запис опису бота Telegram може й обмежити.
RENEW_EVERY = 300.0
# Скільки запис лишається чинним. Комп'ютер, який заснув чи вимкнувся, не
# встигає прибрати за собою — без строку друга копія чекала б його вічно.
STALE_AFTER = 720.0
# Після перезапуску Telegram ще з хвилину тримає наш старий запит і відповідає
# «Conflict» нам самим. Другою копією вважаємо лише те, що триває довше.
CONFLICT_SPAN = 180.0
CONFLICT_GAP = 300.0
REMIND_EVERY = 6 * 3600.0


@dataclass(frozen=True)
class Lease:
    owner: str
    host: str
    at: float
    main: bool = False

    @classmethod
    def parse(cls, text: str) -> Lease | None:
        if not text.startswith(MARKER):
            return None
        try:
            body = json.loads(text[len(MARKER):])
            return cls(str(body["id"]), str(body["host"]), float(body["at"]),
                       bool(body.get("main")))
        except (ValueError, KeyError, TypeError):
            return None

    def dump(self) -> str:
        return MARKER + json.dumps(
            {"id": self.owner, "host": self.host, "at": int(self.at),
             "main": self.main},
            ensure_ascii=False, separators=(",", ":"),
        )


class TwinGuard:
    """Домовляється з іншою копією, хто фармить.

    `read` повертає текст слота або None, якщо прочитати не вдалось. Різниця
    принципова: «порожньо» означає «місце вільне», а «не вдалось» — «не знаю»,
    і від незнання не можна ні ставати на паузу, ні знімати її.
    """

    def __init__(self, miner: MinerClient, *,
                 read: Callable[[], Awaitable[str | None]],
                 write: Callable[[str], Awaitable[Any]],
                 on_role: Callable[[bool], None] = lambda active: None,
                 host: str = "", clock: Callable[[], float] = time):
        self._miner = miner
        self._read = read
        self._write = write
        self._on_role = on_role
        self._clock = clock
        self.owner = uuid4().hex[:12]
        self.host = host or platform.node() or "?"
        self.holding = False
        self._wake = asyncio.Event()
        # Коли запис востаннє мінявся за НАШИМ годинником: на другому
        # комп'ютері час може бути збитий, і самому `at` вірити не можна.
        self._seen: str | None = None
        self._changed_at = -STALE_AFTER
        self._conflict_since: float | None = None
        self._conflict_last = 0.0
        self._reminded = -REMIND_EVERY

    @property
    def main(self) -> bool:
        return bool(self._miner.settings.primary_pc)

    async def run(self) -> None:
        await self.start()
        while True:
            await sleep_unless(self._wake, CHECK_EVERY)
            self._wake.clear()
            try:
                await self.tick()
            except Exception:
                # Захист не сміє завалити те, що захищає: фарм іде й без нього.
                log.exception("Перевірка другої копії не вдалась")

    async def start(self) -> None:
        """Запущена копія забирає фарм собі — якщо не працює основний комп'ютер."""
        lease = self._fresh(await self._read() or "")
        if lease is not None and self._must_yield(lease):
            self._stand_down(lease)
        else:
            await self.claim()

    def _fresh(self, text: str) -> Lease | None:
        """Чинний запис. Прострочений — те саме, що порожнє місце."""
        now = self._clock()
        if text != self._seen:
            if self._seen is not None:
                self._changed_at = now
            self._seen = text
        lease = Lease.parse(text)
        if lease is None:
            return None
        return lease if now - max(lease.at, self._changed_at) < STALE_AFTER else None

    def _must_yield(self, lease: Lease) -> bool:
        return lease.owner != self.owner and lease.main and not self.main

    def _stand_down(self, lease: Lease) -> None:
        self.holding = False
        self._on_role(False)
        # Людина вже поставила паузу сама — її рішення не перейменовуємо,
        # інакше потім самі ж його й скасуємо.
        if not self._miner.user_paused:
            self._miner.stand_down(lease.host, main=self._must_yield(lease))

    async def claim(self) -> None:
        text = Lease(self.owner, self.host, self._clock(), self.main).dump()
        if await self._write(text):
            self.holding = True
            self._on_role(True)
        else:
            log.warning("Не вдалося позначити цю копію активною — повторю за хвилину")

    async def release(self) -> None:
        """Прибрати за собою, щоб інша копія підхопила фарм за хвилину."""
        if not self.holding:
            return
        self.holding = False
        # Поки ми закривались, місце могла зайняти інша копія — її не чіпаємо.
        lease = Lease.parse(await self._read() or "")
        if lease is not None and lease.owner == self.owner:
            await self._write("")

    async def tick(self) -> None:
        text = await self._read()
        if text is None:
            return
        lease = self._fresh(text)
        now = self._clock()
        miner = self._miner

        if lease is not None and lease.owner != self.owner:
            if self.main and not lease.main:
                # Ми основні: хоч би коли запустили другу, фарм тут.
                await self._take_back()
            elif self.holding or self._must_yield(lease):
                if self.holding or not miner.user_paused:
                    self._stand_down(lease)
            elif not miner.user_paused:
                # «Продовжити» натиснули тут — отже, фармити мусить ця копія.
                await self.claim()
            return

        if miner.yielded_to:
            await self._take_back()
        elif not self.holding:
            if not miner.user_paused:
                await self.claim()
        elif lease is None or lease.main != self.main or now - lease.at >= RENEW_EVERY:
            await self.claim()

    async def _take_back(self) -> None:
        await self.claim()
        if self.holding and self._miner.yielded_to:
            self._miner.stand_up()

    def conflict(self) -> None:
        """Telegram каже, що команди бота забирає ще хтось."""
        now = monotonic()
        if self._conflict_since is None or now - self._conflict_last > CONFLICT_GAP:
            self._conflict_since = now
            self._wake.set()
        self._conflict_last = now
        # Сюди доходить лише випадок, коли сусід скриньки не розуміє: стара
        # версія програми. Домовитись із нею не можна — можна тільки сказати.
        if (self.holding and now - self._conflict_since >= CONFLICT_SPAN
                and now - self._reminded >= REMIND_EVERY):
            self._reminded = now
            self._miner.events.emit(TwinSuspected())


class ElsewhereWatch:
    """Помічає чужий перегляд за відповіддю самого Twitch — без Telegram.

    Twitch називає канал, якому рахує хвилини. Сам по собі інший канал ще
    нічого не означає: після перемикання він якийсь час віддає попередній. А
    от коли хвилини на чужому каналі РОСТУТЬ, його хтось дивиться просто зараз.
    """

    GROWTHS = 3

    def __init__(self) -> None:
        self._channel = ""
        self._minutes = 0
        self._grown = 0
        self._told = -REMIND_EVERY

    def note(self, session: dict[str, Any], ours: int | str, *,
             now: float | None = None) -> str:
        """Ім'я чужого каналу, якщо саме час про нього сказати, інакше «»."""
        channel = session.get("channel") or {}
        found = str(channel.get("id") or "")
        minutes = int(session.get("currentMinutesWatched") or 0)
        if not found or found == str(ours):
            self._channel, self._grown = "", 0
            return ""
        if found != self._channel:
            self._channel, self._minutes, self._grown = found, minutes, 0
            return ""
        if minutes > self._minutes:
            self._grown += 1
        self._minutes = minutes
        clock = monotonic() if now is None else now
        if self._grown < self.GROWTHS or clock - self._told < REMIND_EVERY:
            return ""
        self._told = clock
        return str(channel.get("displayName") or channel.get("name") or found)
