"""Зріз для веб-панелі: телефон має бачити той самий стан, що й вікно."""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from core.events import (
    ChannelSnapshot,
    DropClaimed,
    DropProgress,
    ProgressStalled,
    StatusChanged,
    WatchingChanged,
    WatchUncounted,
)
from core.festive import season
from core.web_panel import GROWING_WINDOW, LABELS, PanelState
from tests.core_cases.support import check, miner


def panel_state_checks() -> None:
    twitch = miner()
    state = PanelState(twitch)
    channel = ChannelSnapshot(1, "one", "Rust", 5, True, True, False)
    here = SimpleNamespace(name="one", game=None, stream=None)

    def farm(paused: bool = False, watching: bool = True) -> str:
        state.client = SimpleNamespace(paused=paused, current_channel=here if watching else None)
        try:
            return state._farm_state()
        finally:
            state.client = twitch

    check("панель: до першого каналу — «чекає»", farm() == "idle")
    state.on_event(WatchingChanged(channel))
    check("панель: дивимось — «іде»", farm() == "going")
    check("панель: пауза важливіша за канал", farm(paused=True) == "paused")
    check("панель: без каналу — «чекає»", farm(watching=False) == "idle")
    state.on_event(ProgressStalled("one", 9, ""))
    check("панель: застій видно", farm() == "stalled")
    state.on_event(WatchUncounted("one", 3))
    check("панель: незарахований перегляд видно", farm() == "uncounted")
    state.on_event(DropProgress("Far", "Rust", 10, 240, "Winter"))
    state.on_event(DropProgress("Near", "Rust", 100, 120, "Winter"))
    check("панель: нові хвилини повертають «іде»", farm() == "going")
    check("панель: найближчий до завершення — першим",
          [row["name"] for row in state._growing()] == ["Near", "Far"])
    state.on_event(DropClaimed("Near", "Rust", "Hat"))
    check("панель: забраний дроп більше не «фармиться»",
          [row["name"] for row in state._growing()] == ["Far"])
    tones = [row["tone"] for row in state.logs]
    check("панель: журнал позначає збої та нагороду", tones == ["err", "err", "ok"], str(tones))
    with patch("core.web_panel.monotonic", return_value=10**9 + GROWING_WINDOW):
        check("панель: старий прогрес зникає", state._growing() == [])
    state.on_event(DropProgress("Far", "Rust", 11, 240))
    state.on_event(WatchingChanged(None))
    check("панель: канал зник — порожньо", farm() == "idle" and not state.growing)
    state.on_event(StatusChanged("x"))
    state.on_event(StatusChanged("x"))
    check("панель: той самий статус пишеться раз", [r["text"] for r in state.logs].count("x") == 1)
    shot = state.snapshot()
    check("панель: зріз має все для екрана",
          {"farm", "growing", "palette", "rainbow", "campaigns"} <= set(shot))

    with patch("core.web_panel.season", return_value=True):
        check("свято: панель одягнена", state.snapshot()["festive"] is True)
        twitch.settings.festive = False
        check("свято: вимикач діє", state.snapshot()["festive"] is False)
        twitch.settings.festive = True
    for day, wanted in ((date(2026, 12, 19), False), (date(2026, 12, 20), True),
                        (date(2027, 1, 1), True), (date(2027, 1, 10), True),
                        (date(2027, 1, 11), False), (date(2027, 7, 1), False)):
        check(f"свято: {day:%d.%m}", season(day) is wanted)

    # Ключ, якого сервер не передав, людина побачила б на екрані сирим.
    web = Path(__file__).resolve().parents[2] / "webui"
    page = (web / "index.html").read_text(encoding="utf-8")
    script = (web / "app.js").read_text(encoding="utf-8")
    used = set(re.findall(r'data-i18n="(\w+)"', page))
    used |= set(re.findall(r'\bt\("(\w+[a-z])"', script))
    check("панель: усі написи передаються", used <= set(LABELS), str(used - set(LABELS)))
    ids = set(re.findall(r'\bid="([\w-]+)"', page))
    wanted = set(re.findall(r'\$\("([\w-]+)"\)', script))
    check("панель: скрипт і сторінка збігаються", wanted <= ids, str(wanted - ids))
