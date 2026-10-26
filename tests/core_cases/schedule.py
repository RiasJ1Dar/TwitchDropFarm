"""Межі розкладу та взаємодія з ручними командами, без справжнього фарму."""
from datetime import datetime, timedelta, timezone

from core.config import Stage
from core.events import Command, CommandType
from core.schedule import FarmSchedule, parse_time
from tests.core_cases.support import check, miner


def schedule_checks() -> None:
    print("\n[Розклад] Дні, нічні проміжки та незалежна ручна пауза")

    def config(start="08:00", end="23:00", days=None, enabled=True):
        return {"enabled": enabled, "days": [0] if days is None else days,
                "start": start, "end": end}

    def at(day=0, hour=8, minute=0):
        return datetime(2026, 10, 26 + day, hour, minute, tzinfo=timezone.utc)

    day = FarmSchedule.from_config(config())
    for name, now, allowed in (
        ("до початку", at(hour=7, minute=59), False),
        ("початок включений", at(), True),
        ("остання хвилина", at(hour=22, minute=59), True),
        ("кінець виключений", at(hour=23), False),
        ("інший день", at(day=1), False),
    ):
        check(name, day.allows(now) is allowed)
    night = FarmSchedule.from_config(config("22:00", "06:00"))
    check("ніч починається в понеділок", night.allows(at(hour=22)))
    check("вівторок до кінця ночі належить понеділку", night.allows(at(1, 5, 59)))
    check("ранок понеділка не належить його майбутній ночі", not night.allows(at(0, 5)))
    check("ніч завершується точно на межі", not night.allows(at(1, 6)))
    sunday = FarmSchedule.from_config(config("22:00", "06:00", [6]))
    check("Нд → Пн перетинає тиждень", sunday.allows(at(hour=1)))
    full = FarmSchedule.from_config(config("08:00", "08:00"))
    check("однаковий час означає вибрану календарну добу",
          full.allows(at(hour=0)) and full.allows(at(hour=23, minute=59))
          and not full.allows(at(1, 7)))
    disabled = FarmSchedule.from_config(config(days=[], enabled=False))
    check("типово вимкнений розклад нічого не обмежує", disabled.allows(at(2, 3)))
    check("частковий старий конфіг має безпечні defaults",
          FarmSchedule.from_config({}).allows(at()))
    for bad in ("8:00", "24:00", "12:60", "-1:00", "aa:bb", "１２:００", None, 800):
        try:
            parse_time(bad)
        except ValueError:
            check(f"некоректний час {bad!r} відхилено", True)
        else:
            check(f"некоректний час {bad!r} відхилено", False)
    for bad in ([], [-1], [7], [True], "0"):
        try:
            FarmSchedule.from_config(config(days=bad))
        except ValueError:
            check(f"некоректні дні {bad!r} відхилено", True)
        else:
            check(f"некоректні дні {bad!r} відхилено", False)
    check("переведення годинника не прив'язує дозволи до UTC",
          night.allows(at(1, 2).replace(tzinfo=timezone(timedelta(hours=2))))
          == night.allows(at(1, 2).replace(tzinfo=timezone(timedelta(hours=3)), fold=1)))

    # Незалежне порівняння з тижневими інтервалами, 10080 хвилин на сценарій.
    for start, end in ((480, 1380), (1320, 360)):
        selected = [0, 2, 6]
        schedule = FarmSchedule.from_config(config(f"{start//60:02}:{start%60:02}",
                                                  f"{end//60:02}:{end%60:02}", selected))
        intervals = [(d*1440+start, d*1440+end+(1440 if end < start else 0))
                     for d in selected]
        matches = True
        for minute in range(7*1440):
            wanted = any(left <= probe < right for left, right in intervals
                         for probe in (minute, minute+7*1440))
            actual = schedule.allows(at(hour=0) + timedelta(minutes=minute))
            matches = matches and actual == wanted
        check(f"10080 хвилин тижня: {start} → {end}", matches)

    twitch = miner()
    twitch.settings.farm_schedule = config()
    twitch.go(Stage.PICK_CHANNEL)
    twitch._sync_schedule(at(hour=23))
    check("закриття проміжку зупиняє цикл", twitch.paused and twitch._stage is Stage.IDLE)
    twitch._sync_schedule(at(hour=9))
    check("початок проміжку відновлює інвентар",
          not twitch.paused and twitch._stage is Stage.LOAD_INVENTORY)
    twitch._apply(Command(CommandType.PAUSE))
    twitch._sync_schedule(at(hour=23))
    twitch._sync_schedule(at(hour=9))
    check("розклад не скасовує ручну паузу", twitch._paused and twitch.paused)
    check("ручна пауза лишає цикл у простої", twitch._stage is Stage.IDLE)
    twitch.settings.farm_schedule = config(days=[])
    twitch._sync_schedule(at())
    check("зіпсований розклад закриває фарм і називає помилку",
          twitch.paused and twitch._schedule_error == "days")
    twitch._apply(Command(CommandType.RESUME))
    check("Продовжити не обходить зіпсований розклад", twitch.paused and not twitch._paused)
    twitch.settings.farm_schedule = config(enabled=False)
    twitch._apply(Command(CommandType.SCHEDULE_CHANGED))
    check("вимкнення розкладу відновлює фарм і прибирає помилку",
          not twitch.paused and not twitch._schedule_error)
    twitch._apply(Command(CommandType.PAUSE))
    twitch._apply(Command(CommandType.SCHEDULE_CHANGED))
    check("застосування налаштувань не скасовує ручну паузу", twitch._paused)
    twitch.go(Stage.QUIT)
    twitch._sync_schedule(at(hour=23))
    check("оновлення розкладу не скасовує вихід", twitch._stage is Stage.QUIT)
    twitch.go(Stage.PICK_CHANNEL)
    twitch._paused = False
    twitch.settings.farm_schedule = config(days=[])
    check("захист перегляду спрацьовує ще до наступного тіку", not twitch.watch_allowed)
    twitch._apply(Command(CommandType.RELOAD))
    twitch.watch(None)
    check("перечитування інвентаря не обходить закритий розклад",
          twitch.current_channel is None)
