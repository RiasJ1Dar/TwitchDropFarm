"""Вікно входу у встановленому браузері користувача (Edge, потім Chrome).

Нічого не завантажуємо — це прямо випливає з вимоги «без додаткових рантаймів».
У саму сторінку програма не втручається: не виконує в ній коду, не заповнює полів
і не тисне кнопок. Усе, що їй треба, — адреси відкритих вкладок, а їх браузер
віддає звичайним HTTP на локальному порту.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import socket
import subprocess
from contextlib import suppress
from pathlib import Path

import aiohttp

from core.config import BROWSER_LOCATIONS as BROWSER_CANDIDATES
from core.config import BROWSER_PROFILE
from core.exceptions import BrowserException
from core.i18n import t

logger = logging.getLogger("TwitchDrops")


def _is_snap_browser(path: Path) -> bool:
    """Snap Chromium не вміє чужий --user-data-dir через confinement."""
    parts = path.resolve().parts
    return "snap" in parts


def find_browser(preferred: str = "") -> Path:
    """Знаходить виконуваний файл браузера. `preferred` — шлях із налаштувань.

    Snap Chromium пропускаємо (крім явного `browser_path`): CDP-профіль у
    нашій теці стану snap не пускає.
    """
    if preferred:
        path = Path(preferred)
        if path.is_file():
            return path
        raise BrowserException(t("login_bad_path", path=preferred))

    snap_hit: Path | None = None

    def _accept(path: Path) -> Path | None:
        nonlocal snap_hit
        if _is_snap_browser(path):
            snap_hit = snap_hit or path
            return None
        return path

    for candidate in BROWSER_CANDIDATES:
        if candidate and os.path.isfile(candidate):
            chosen = _accept(Path(candidate))
            if chosen is not None:
                return chosen
    # На Linux/macOS браузер часто лише в PATH (пакетний менеджер, Homebrew).
    for name in (
        "google-chrome-stable",
        "google-chrome",
        "microsoft-edge",
        "microsoft-edge-stable",
        "msedge",
        "chromium",
        "chromium-browser",
        "brave-browser",
    ):
        found = shutil.which(name)
        if found:
            chosen = _accept(Path(found))
            if chosen is not None:
                return chosen
    if snap_hit is not None:
        raise BrowserException(t("login_snap"))
    raise BrowserException(t("login_no_browser"))


def _free_port() -> int:
    """Просимо в ОС вільний порт, щоб не конфліктувати з чужим debug-портом."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class LoginWindow:
    """Окреме вікно браузера з власним профілем програми.

    Профіль зберігається між запусками — це те, завдяки чому повторний вхід
    не потребує повторного введення пароля.
    """

    # стільки опитувань поспіль без відповіді означає, що вікна вже немає
    SILENT_LIMIT = 10

    def __init__(self, executable: Path):
        self._executable = executable
        self._port = _free_port()
        self._process: subprocess.Popen[bytes] | None = None
        self._http: aiohttp.ClientSession | None = None
        self._silent = 0

    @property
    def _base(self) -> str:
        return f"http://127.0.0.1:{self._port}"

    async def open(self, url: str) -> None:
        BROWSER_PROFILE.mkdir(parents=True, exist_ok=True)
        args = [
            str(self._executable),
            f"--remote-debugging-port={self._port}",
            f"--user-data-dir={BROWSER_PROFILE}",
            "--no-first-run",
            "--no-default-browser-check",
            # Edge сам входить у новий профіль обліковим записом Windows і
            # починає тягти туди паролі й журнал. Для входу в Twitch це зайве.
            "--disable-sync",
            "--disable-features=Translate,msImplicitSignin",
            "--new-window",
            url,
        ]
        logger.info(f"Відкриваю вікно входу: {self._executable.name}")
        try:
            self._process = subprocess.Popen(
                args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
            )
        except OSError as error:
            raise BrowserException(t("login_browser_failed", error=error)) from error
        self._http = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5))
        await self._wait_open()

    async def _wait_open(self, timeout: float = 30.0) -> None:
        deadline = asyncio.get_running_loop().time() + timeout
        while asyncio.get_running_loop().time() < deadline:
            if await self._pages():
                return
            if self._process is not None and self._process.poll() is not None:
                # Той самий профіль уже відкритий: новий процес віддає адресу
                # старому вікну й завершується, а порту, який ми чекаємо, немає.
                raise BrowserException(t("login_window_busy"))
            await asyncio.sleep(0.2)
        raise BrowserException(t("login_browser_failed", error="timeout"))

    async def _pages(self) -> list[str] | None:
        """Адреси вкладок; None — браузер не відповів."""
        assert self._http is not None
        try:
            async with self._http.get(f"{self._base}/json/list") as response:
                targets = await response.json(content_type=None)
        except (aiohttp.ClientError, OSError, asyncio.TimeoutError, ValueError):
            return None
        return [str(target.get("url", "")) for target in targets
                if target.get("type") == "page"]

    async def addresses(self) -> list[str] | None:
        """Адреси вкладок. None — вікно закрили."""
        pages = await self._pages()
        if pages is not None:
            self._silent = 0
            return pages or None
        self._silent += 1
        gone = self._process is None or self._process.poll() is not None
        return None if gone or self._silent >= self.SILENT_LIMIT else []

    async def open_tab(self, url: str) -> None:
        assert self._http is not None
        try:
            async with self._http.put(f"{self._base}/json/new?{url}") as response:
                await response.read()
        except (aiohttp.ClientError, OSError, asyncio.TimeoutError) as error:
            logger.warning(f"Не вдалося відкрити вкладку входу: {type(error).__name__}")

    async def close(self) -> None:
        """Закриває вікно. Спершу проханням: убитий браузер не встигає записати
        cookie, і наступного разу Twitch знову питав би пароль."""
        if self._http is not None:
            await self._ask_to_close(self._http)
            await self._http.close()
            self._http = None
        process, self._process = self._process, None
        if process is None:
            return
        for _ in range(50):
            if process.poll() is not None:
                return
            await asyncio.sleep(0.1)
        logger.warning("Браузер не закрився на прохання, зупиняю")
        with suppress(OSError):
            process.kill()

    async def _ask_to_close(self, http: aiohttp.ClientSession) -> None:
        try:
            async with http.get(f"{self._base}/json/version") as response:
                about = await response.json(content_type=None)
            async with http.ws_connect(about["webSocketDebuggerUrl"]) as socket_:
                await socket_.send_str(json.dumps({"id": 1, "method": "Browser.close"}))
                await socket_.receive(timeout=5)
        except (aiohttp.ClientError, OSError, asyncio.TimeoutError, ValueError, KeyError):
            # вікно вже закрите людиною — просити нікого
            logger.debug("Браузер уже не відповідає")
