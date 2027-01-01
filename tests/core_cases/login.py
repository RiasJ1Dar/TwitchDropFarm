"""Регресії: вхід через браузер і settings.json, вписаний руками."""
from __future__ import annotations

import asyncio
import tempfile
import types
from pathlib import Path
from typing import ClassVar
from urllib.parse import parse_qs, urlsplit

from auth import flow
from core import protocol
from core import settings as settings_module
from core.events import Command, CommandType, ControlBus, LoginRequired
from core.exceptions import BrowserException
from core.i18n import t
from core.miner import Miner, Quit
from core.settings import Settings
from tests.core_cases.support import Bus, check

TOKEN = "abcdefghij0123456789klmnopqrst"
HOME = "https://www.twitch.tv/"
LOGIN = "https://www.twitch.tv/login?client_id=x"


class FakeWindow:
    """Вікно, яке віддає заготовлені адреси. None — його закрили."""

    script: ClassVar[list[list[str] | None]] = []
    opened = closed = tabs = 0

    def __init__(self, executable: object):
        self.steps = list(type(self).script)

    async def open(self, url: str) -> None:
        type(self).opened += 1

    async def addresses(self) -> list[str] | None:
        return self.steps.pop(0) if len(self.steps) > 1 else self.steps[0]

    async def open_tab(self, url: str) -> None:
        type(self).tabs += 1
        self.steps = [[f"{HOME}#access_token={TOKEN}"]]

    async def close(self) -> None:
        type(self).closed += 1


def _run(script: list[list[str] | None], *, poll=lambda: False, find=lambda path: path):
    """Один вхід з підставним вікном: (токен, сказане, виняток)."""
    FakeWindow.script = script
    FakeWindow.opened = FakeWindow.closed = FakeWindow.tabs = 0
    said: list[str] = []
    saved = (flow.LoginWindow, flow.find_browser, flow.POLL_SECONDS, flow.STRAY_SECONDS)
    flow.LoginWindow, flow.find_browser = FakeWindow, find  # type: ignore[assignment,misc]
    flow.POLL_SECONDS, flow.STRAY_SECONDS = 0.0, 0.0
    try:
        token = asyncio.run(asyncio.wait_for(flow.browser_login(
            client_id="id", browser_path="", say=said.append,
            announce=lambda: None, poll=poll,
        ), 5))
        return token, said, None
    except Exception as error:
        return "", said, error
    finally:
        flow.LoginWindow, flow.find_browser, flow.POLL_SECONDS, flow.STRAY_SECONDS = saved


def login_checks() -> None:
    print("\n[вхід] вікно браузера")
    url = urlsplit(flow.authorize_url(protocol.ANDROID.client_id))
    asked = parse_qs(url.query)
    check("адреса входу — id.twitch.tv, Android-клієнт, повернення на twitch.tv/",
          url.hostname == "id.twitch.tv" and asked["redirect_uri"] == [HOME]
          and asked["client_id"] == [protocol.ANDROID.client_id]
          and asked["response_type"] == ["token"], str(asked))

    check("токен береться з адреси повернення",
          flow.token_from(f"{HOME}#access_token={TOKEN}&scope=&token_type=bearer") == TOKEN)
    for name, address in {
        "чужий хост": f"https://evil.example/#access_token={TOKEN}",
        "схожий хост": f"https://www.twitch.tv.evil.example/#access_token={TOKEN}",
        "без https": f"http://www.twitch.tv/#access_token={TOKEN}",
        "сторінка входу": LOGIN,
        "відмова": f"{HOME}?error=access_denied",
        "сміття замість токена": f"{HOME}#access_token=%3Cscript%3E",
    }.items():
        check(f"не токен: {name}", flow.token_from(address) == "")

    token, said, error = _run([[LOGIN], [LOGIN], [f"{HOME}#access_token={TOKEN}"]])
    check("людина увійшла — токен є, вікно закрите",
          token == TOKEN and error is None and FakeWindow.closed == 1, f"{error!r}")

    token, _, error = _run([[LOGIN], [HOME]])
    check("увійшла, а токена в адресі нема — просимо ще раз новою вкладкою",
          token == TOKEN and FakeWindow.tabs == 1, f"{error!r} {FakeWindow.tabs}")

    # Закрите вікно: одне повідомлення й тиша, доки людина не попросить.
    calls = {"n": 0}

    def poll_later() -> bool:
        calls["n"] += 1
        if calls["n"] == 20:
            FakeWindow.script = [[f"{HOME}#access_token={TOKEN}"]]
            return True
        return False

    token, said, error = _run([None], poll=poll_later)
    check("закрите вікно не вискакує саме, а чекає на кнопку",
          token == TOKEN and FakeWindow.opened == 2 and calls["n"] >= 20, f"{FakeWindow.opened}")
    check("і каже, яку кнопку натиснути",
          said == [t("login_closed", button=t("reload_inventory"))], str(said))

    def no_browser(path: str) -> Path:
        raise BrowserException("нема браузера")

    calls["n"] = 0

    def poll_quit() -> bool:
        calls["n"] += 1
        if calls["n"] > 5:
            raise Quit()
        return False

    _, said, error = _run([[LOGIN]], poll=poll_quit, find=no_browser)
    check("немає браузера — зрозуміле пояснення, а не KeyError",
          said[:1] == ["нема браузера"] and len(said) == 2 and isinstance(error, Quit), str(said))

    calls["n"] = 0
    _, _, error = _run([[LOGIN]], poll=poll_quit)
    check("зупинка програми під час входу закриває вікно",
          isinstance(error, Quit) and FakeWindow.closed == 1, f"{error!r}")


def login_command_checks() -> None:
    print("\n[вхід] кнопки під час входу")
    applied: list[CommandType] = []
    control = ControlBus()
    miner = types.SimpleNamespace(
        control=control, stopping=False, _apply=lambda command: applied.append(command.type))
    check("без команд — чекаємо", Miner._login_commands(miner) is False)  # type: ignore[arg-type]
    control.send(Command(CommandType.PRIORITY_ADD, "EVE Online"))
    check("чужа команда виконана, але вхід не повторює",
          Miner._login_commands(miner) is False  # type: ignore[arg-type]
          and applied == [CommandType.PRIORITY_ADD])
    control.send(Command(CommandType.RELOAD))
    check("«Перечитати інвентар» — спробувати ще раз",
          Miner._login_commands(miner) is True)  # type: ignore[arg-type]
    miner.stopping = True
    try:
        Miner._login_commands(miner)  # type: ignore[arg-type]
        check("зупинка обриває вхід", False, "винятку немає")
    except Quit:
        check("зупинка обриває вхід", True)

    bus = Bus()
    Miner._ask_to_login(types.SimpleNamespace(events=bus))  # type: ignore[arg-type]
    check("про вхід сказано подією",
          any(isinstance(event, LoginRequired) for event in bus.sent))


def _settings_from(raw: bytes) -> tuple[Settings, Path, Path | None]:
    path = Path(tempfile.mkdtemp()) / "settings.json"
    path.write_bytes(raw)
    saved = settings_module.CONFIG_FILE
    settings_module.CONFIG_FILE = path
    try:
        loaded = Settings()
    finally:
        settings_module.CONFIG_FILE = saved
    return loaded, path, loaded.take_broken()


def settings_by_hand_checks() -> None:
    print("\n[settings.json] вписане руками")
    edge = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe"
    raw = '{"language": "en",\n "browser_path": "%s",\n "priority": ["EVE Online"]}'

    loaded, _, broken = _settings_from((raw % edge).encode())
    check("шлях зі скарги №8 читається разом з рештою файла",
          loaded.browser_path == edge and loaded.priority == ["EVE Online"] and broken is None,
          loaded.browser_path)
    loaded, _, _ = _settings_from((raw % edge.replace("\\", "\\\\")).encode())
    check("правильно записаний шлях не змінюється", loaded.browser_path == edge,
          loaded.browser_path)
    tricky = "D:\\temp\\new\\browser.exe"
    loaded, _, _ = _settings_from((raw % tricky).encode())
    check("\\t, \\n і \\b у шляху — не табуляція", loaded.browser_path == tricky,
          repr(loaded.browser_path))
    share = "\\\\server\\apps\\chrome.exe"
    loaded, _, _ = _settings_from((raw % share).encode())
    check("мережевий шлях", loaded.browser_path == share, loaded.browser_path)
    loaded, _, broken = _settings_from(b"\xef\xbb\xbf" + b'{"language": "en"}')
    check("файл із BOM читається", loaded.language == "en" and broken is None)

    bad = b'{"language": "en", "priority": ["EVE Online"'
    loaded, path, broken = _settings_from(bad)
    check("зламаний файл: стандартні налаштування і копія поруч",
          loaded.priority == [] and broken == path.with_name("settings.json.broken")
          and broken.read_bytes() == bad, str(broken))
    check("про копію кажемо один раз", loaded.take_broken() is None)
