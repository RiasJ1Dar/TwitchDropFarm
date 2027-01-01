"""Замовлений інвентар не губиться, а дві копії домовляються, хто фармить."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

from core.config import STALL_LIMIT, Stage
from core.events import Command, CommandType, TwinPaused, TwinResumed, TwinSuspected
from core.toolbox import Game, sleep_unless
from core.twin import (
    CONFLICT_SPAN,
    MARKER,
    RENEW_EVERY,
    STALE_AFTER,
    ElsewhereWatch,
    Lease,
    TwinGuard,
)
from core.watchdog import StallDetector
from tests.core_cases.channels import Candidate
from tests.core_cases.support import Bus, check, miner


def reload_checks() -> None:
    print("\n[twin] Замовлений інвентар не губиться")

    async def lost_reload() -> None:
        # 22.12.2026 09:08: годинний таймер спрацював, поки тривав пошук
        # каналів. Пошук затер прохання, і програма стояла 147 годин.
        twitch = miner()
        game = Game({"id": "1", "name": "Game"})
        channel = Candidate(1, game)
        twitch.topics = SimpleNamespace(subscribe=lambda _: None, unsubscribe=lambda _: None)
        twitch.can_farm = lambda _: True
        twitch.channel_selector.channels[1] = channel
        twitch.watch_session.activate(channel)

        async def discover(*_args, **_kwargs):
            twitch.go(Stage.LOAD_INVENTORY)
            return []

        twitch.channel_selector.discover = discover
        twitch._stage = Stage.FIND_CHANNELS
        await twitch._find_channels()
        check("пошук каналів не затирає замовлений інвентар",
              twitch._stage is Stage.LOAD_INVENTORY, str(twitch._stage))

        twitch._reload_due = False
        twitch.go(Stage.PICK_CHANNEL)
        check("прочитаний інвентар далі не нав'язується", twitch._stage is Stage.PICK_CHANNEL)

        twitch.go(Stage.LOAD_INVENTORY)
        twitch._apply(Command(CommandType.PAUSE))
        check("пауза сильніша за замовлений інвентар", twitch._stage is Stage.IDLE)
        twitch.go(Stage.QUIT)
        check("вихід сильніший за замовлений інвентар", twitch._stage is Stage.QUIT)

    async def upkeep_repeats() -> None:
        twitch = miner()
        rounds: list[int] = []
        third = asyncio.Event()

        async def soon() -> None:
            rounds.append(1)
            if len(rounds) >= 3:
                third.set()
                await asyncio.Future()

        twitch._until_reload_time = soon
        task = asyncio.ensure_future(twitch._upkeep())
        await asyncio.wait_for(third.wait(), 2)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        check("годинний таймер нагадує ще раз, а не вмирає", len(rounds) == 3)

    async def cancel_is_heard() -> None:
        # CI на 3.10: подія й скасування збіглись, і скасування зникло.
        event, passed = asyncio.Event(), []

        async def loop() -> None:
            await sleep_unless(event, 30)
            passed.append(1)

        task = asyncio.ensure_future(loop())
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        event.set()
        await asyncio.sleep(0)
        task.cancel()
        await asyncio.wait((task,), timeout=1)
        check("скасування не губиться, коли подія спрацювала тієї ж миті",
              task.cancelled() and not passed)
        check("подія будить раніше за строк", await sleep_unless(event, 30))
        event.clear()
        check("строк минає без події", not await sleep_unless(event, 0.01))

    asyncio.run(cancel_is_heard())
    asyncio.run(lost_reload())
    asyncio.run(upkeep_repeats())

    # Хвилина приходить між перевірками: `before` її вже містить.
    bus, detector = Bus(), StallDetector()
    for minute in range(20):
        detector.check(minute, minute, "канал", bus, now=minute * 60.0)
    check("рух між перевірками — не застій", bus.sent == [], str(bus.sent))
    for minute in range(20, 20 + STALL_LIMIT + 3):
        detector.check(19, 19, "канал", bus, now=minute * 60.0)
    check("справжній застій ловиться й далі", len(bus.sent) == 2, str(bus.sent))

    async def counted_from_inventory() -> None:
        twitch = miner()
        applied: list[int] = []
        drop = SimpleNamespace(id="d", counted_minutes=30, set_counted=applied.append)
        twitch._by_id = {"c": SimpleNamespace(next_drop=drop)}
        twitch._counts_here = lambda *_: True
        calls = []

        async def graphql(_payload):
            calls.append(1)
            return {"data": {"currentUser": {"inventory": {"dropCampaignsInProgress": [
                {"id": "c", "timeBasedDrops": [
                    {"id": "d", "self": {"currentMinutesWatched": 36}},
                    {"id": "e", "self": {"currentMinutesWatched": 5}},
                ]},
                {"id": "чужа", "timeBasedDrops": []},
            ]}}}}

        twitch.graphql = graphql
        channel = Candidate(1, Game({"id": "1", "name": "Game"}))
        await twitch._sync_counted(channel)
        await twitch._sync_counted(channel)
        check("хвилини за чужим дропом беремо з інвентаря", applied == [36], str(applied))
        check("і не частіше, ніж раз на дві хвилини", len(calls) == 1)

    asyncio.run(counted_from_inventory())


def twin_checks() -> None:
    print("\n[twin] Дві копії на різних комп'ютерах")

    class Slot:
        """Спільна скринька: опис бота, який бачать обидві копії."""

        def __init__(self) -> None:
            self.text: str | None = ""
            self.writes = 0
            self.now = 1_000_000.0

        def copy(self, host: str, *,
                 main: bool = False) -> tuple[TwinGuard, SimpleNamespace, list[bool]]:
            bus = Bus()
            twitch = SimpleNamespace(user_paused=False, yielded_to="", events=bus,
                                     settings=SimpleNamespace(primary_pc=main))

            def stand_down(other: str, *, main: bool = False) -> None:
                twitch.user_paused, twitch.yielded_to = True, other
                bus.emit(TwinPaused(host=other, main=main))

            def stand_up() -> None:
                other, twitch.yielded_to, twitch.user_paused = twitch.yielded_to, "", False
                bus.emit(TwinResumed(host=other))

            async def read() -> str | None:
                return self.text

            async def write(text: str) -> bool:
                if self.text is None:
                    return False
                self.text, self.writes = text, self.writes + 1
                return True

            twitch.stand_down, twitch.stand_up = stand_down, stand_up
            roles: list[bool] = []
            return (TwinGuard(twitch, read=read, write=write, on_role=roles.append,
                              host=host, clock=lambda: self.now), twitch, roles)

    async def scenario() -> None:
        slot = Slot()
        a, miner_a, roles_a = slot.copy("PC-A")
        b, miner_b, _ = slot.copy("PC-B")

        await a.claim()
        await a.tick()
        check("одна копія фармить без перешкод", not miner_a.user_paused and roles_a == [True])
        writes = slot.writes
        await a.tick()
        check("зайвих записів у бота немає", slot.writes == writes)
        slot.now += RENEW_EVERY
        await a.tick()
        check("позначка активної копії поновлюється", slot.writes == writes + 1)

        await b.claim()
        await a.tick()
        await b.tick()
        check("фармить та, яку запущено останньою",
              miner_a.yielded_to == "PC-B" and not miner_b.user_paused)
        check("поступлена копія віддає команди бота", roles_a[-1] is False)
        sent = [e for e in miner_a.events.sent if isinstance(e, TwinPaused)]
        check("про паузу сказано, і названо комп'ютер", [e.host for e in sent] == ["PC-B"])
        await a.tick()
        await a.tick()
        check("пауза стійка, без повторних повідомлень", len(miner_a.events.sent) == 1)

        # «Продовжити» на PC-A
        miner_a.user_paused, miner_a.yielded_to = False, ""
        await a.tick()
        await b.tick()
        check("«Продовжити» перебирає фарм назад",
              not miner_a.user_paused and miner_b.yielded_to == "PC-A")

        await a.release()
        await b.tick()
        check("закрита копія звільняє місце — друга фармить сама",
              not miner_b.user_paused and not miner_b.yielded_to
              and isinstance(miner_b.events.sent[-1], TwinResumed))

        # PC-B заснув: прибрати за собою він не встиг
        await a.claim()
        await b.tick()
        slot.now += STALE_AFTER + 1
        await b.tick()
        check("заснулий комп'ютер не тримає місце вічно", not miner_b.user_paused)
        await a.tick()
        check("прокинувшись, він бачить нову копію й поступається", miner_a.yielded_to == "PC-B")

        # Telegram недоступний: незнання — не привід щось міняти
        saved, slot.text = slot.text, None
        before = (miner_a.user_paused, miner_b.user_paused)
        await a.tick()
        await b.tick()
        check("без зв'язку з Telegram ролі не міняються",
              before == (miner_a.user_paused, miner_b.user_paused))
        slot.text = saved

        await a.release()
        lease = Lease.parse(slot.text or "")
        check("поступлена копія чужу позначку не стирає",
              lease is not None and lease.host == "PC-B")

        # Людина поставила паузу сама: чужий відхід її не скасовує
        c, miner_c, _ = slot.copy("PC-C")
        await c.claim()
        miner_c.user_paused = True
        await b.claim()
        await c.tick()
        await b.release()
        await c.tick()
        check("ручну паузу захист не чіпає", miner_c.user_paused and not miner_c.yielded_to)

    async def main_computer() -> None:
        slot = Slot()
        home, miner_h, _ = slot.copy("HOME", main=True)
        work, miner_w, _ = slot.copy("WORK")
        await home.start()
        await work.start()
        await home.tick()
        check("другий комп'ютер, запущений пізніше, фарму в основного не забирає",
              not miner_h.user_paused and miner_w.yielded_to == "HOME")
        check("і пояснює, що чекає саме на основний",
              [e.main for e in miner_w.events.sent if isinstance(e, TwinPaused)] == [True])

        miner_w.user_paused, miner_w.yielded_to = False, ""
        await work.tick()
        await home.tick()
        check("«Продовжити» на другому основного не перебиває",
              not miner_h.user_paused and miner_w.yielded_to == "HOME")

        await home.release()
        await work.tick()
        check("основний вимкнено — фармить другий", not miner_w.user_paused and work.holding)

        home, miner_h, _ = slot.copy("HOME", main=True)
        await home.start()
        await work.tick()
        check("основний повернувся — другий одразу поступається",
              home.holding and miner_w.yielded_to == "HOME")

        # Основний заснув і прокинувся, а місце тим часом зайняв другий
        slot.now += STALE_AFTER + 1
        await work.tick()
        check("основний заснув — другий підхопив", work.holding)
        await home.tick()
        await work.tick()
        check("основний прокинувся — забрав фарм назад",
              not miner_h.user_paused and miner_w.yielded_to == "HOME")

        # Галочку поставили на ходу, коли фармив інший
        slot = Slot()
        one, miner_1, _ = slot.copy("ONE")
        two, miner_2, _ = slot.copy("TWO")
        await one.start()
        await two.start()
        await one.tick()
        miner_1.settings.primary_pc = True
        await one.tick()
        await two.tick()
        check("галочка діє без перезапуску",
              not miner_1.user_paused and miner_2.yielded_to == "ONE")

        # Обидва позначені: діє звичайне правило, без перетягування
        slot = Slot()
        one, miner_1, _ = slot.copy("ONE", main=True)
        two, miner_2, _ = slot.copy("TWO", main=True)
        await one.start()
        await two.start()
        for _ in range(4):
            await one.tick()
            await two.tick()
        check("галочка на обох ігнорується: фармить запущена останньою",
              miner_1.yielded_to == "TWO" and not miner_2.user_paused)
        check("і копії не перетягують фарм одна в одної", len(miner_1.events.sent) == 1)

        # Годинник другого комп'ютера відстає на годину
        slot = Slot()
        good, miner_g, _ = slot.copy("GOOD")
        slow, _, _ = slot.copy("SLOW", main=True)
        slow._clock = lambda: slot.now - 3600
        await good.start()
        await slow.start()
        await good.tick()
        check("збитий годинник не робить живу копію зниклою", miner_g.yielded_to == "SLOW")
        for _ in range(3):
            slot.now += RENEW_EVERY
            await slow.tick()
            await good.tick()
        check("і вона лишається живою, поки поновлює запис", miner_g.yielded_to == "SLOW")

    asyncio.run(scenario())
    asyncio.run(main_computer())

    check("чужий опис бота — не запис копії", Lease.parse("Мій бот") is None)
    check("зіпсований запис не валить", Lease.parse(MARKER + "{") is None)

    # Стара версія скриньки не розуміє — видно лише тривалий Conflict
    import core.twin as twin_module

    guard, twitch, _ = Slot().copy("PC-A")
    guard.holding = True
    real, clock = twin_module.monotonic, [0.0]
    twin_module.monotonic = lambda: clock[0]
    try:
        for second in (0, 2, 6, 14, 30, 60):
            clock[0] = float(second)
            guard.conflict()
        check("Conflict після власного перезапуску — не друга копія", twitch.events.sent == [])
        clock[0] = CONFLICT_SPAN + 1
        guard.conflict()
        guard.conflict()
        check("тривалий Conflict — сказано один раз",
              [type(e) for e in twitch.events.sent] == [TwinSuspected])
    finally:
        twin_module.monotonic = real

    def session(channel_id: str, minutes: int) -> dict:
        return {"channel": {"id": channel_id, "displayName": "Чужий"},
                "currentMinutesWatched": minutes}

    watch = ElsewhereWatch()
    check("свій канал — усе гаразд",
          not any(watch.note(session("1", n), 1, now=n) for n in range(10)))
    check("попередній канал без росту — не чужий перегляд",
          not any(watch.note(session("2", 7), 1, now=n) for n in range(10)))
    told = [watch.note(session("2", 7 + n), 1, now=n) for n in range(12)]
    check("хвилини ростуть на чужому каналі — сказано один раз",
          [name for name in told if name] == ["Чужий"], str(told))
