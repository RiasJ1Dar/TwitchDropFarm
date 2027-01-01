"""Вхід у Twitch через вікно браузера.

Раніше програма брала код пристрою (device flow). Twitch цей шлях для
Android-клієнта закрив: на запит коду відповідає `400 invalid client`. Лишився
звичайний шлях OAuth: людина входить на сторінці Twitch, і він повертає її на
`https://www.twitch.tv/#access_token=…`. Звідти програма й бере токен.

Android-клієнт лишається свідомо: веб-клієнт Twitch вимагає Client-Integrity, а
програмно отриманий веб-токен позначає як бота.

Логін, пароль, 2FA і перевірки Twitch — виключно територія людини.
"""
from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable
from typing import TYPE_CHECKING
from urllib.parse import parse_qs, urlencode, urlsplit

from auth.browser import LoginWindow, find_browser
from core import protocol
from core.exceptions import BrowserException
from core.i18n import t

if TYPE_CHECKING:
    from pathlib import Path

logger = logging.getLogger("TwitchDrops")

# Twitch звіряє адресу повернення посимвольно, скісна риска в кінці — її частина
RETURN_TO = protocol.TWITCH_HOME + "/"
POLL_SECONDS = 0.3
# Людина вже увійшла, а токена в адресі немає: сторінка Twitch могла прибрати
# його раніше, ніж ми глянули. Тоді просимо дозвіл ще раз — входити вдруге не
# треба. Двох спроб досить; далі це вже не збіг, а інша поведінка Twitch.
STRAY_SECONDS = 5.0
MAX_REOPENS = 2


def authorize_url(client_id: str) -> str:
    return protocol.OAUTH_AUTHORIZE + "?" + urlencode({
        "client_id": client_id, "redirect_uri": RETURN_TO, "response_type": "token",
    })


def _is_home(address: str) -> bool:
    parts = urlsplit(address)
    return (parts.scheme == "https" and parts.hostname == "www.twitch.tv"
            and parts.path in ("", "/"))


def token_from(address: str) -> str:
    """Токен з адреси повернення або порожній рядок.

    Хост звіряється точно: чужа сторінка з `#access_token=` у своїй адресі не
    мусить підсунути програмі чужий токен.
    """
    if not _is_home(address):
        return ""
    found = parse_qs(urlsplit(address).fragment).get("access_token", [""])[0]
    return found if re.fullmatch(r"[A-Za-z0-9]{10,}", found) else ""


async def _wait_token(window: LoginWindow, url: str,
                      poll: Callable[[], bool]) -> str:
    """Токен або порожній рядок, якщо вікно закрили."""
    clock = asyncio.get_running_loop().time
    stray_since: float | None = None
    reopens = 0
    while True:
        # кидає виняток, якщо програму зупиняють
        poll()
        addresses = await window.addresses()
        if addresses is None:
            return ""
        for address in addresses:
            if token := token_from(address):
                return token
        if any(_is_home(address) for address in addresses) and reopens < MAX_REOPENS:
            if stray_since is None:
                stray_since = clock()
            elif clock() - stray_since >= STRAY_SECONDS:
                logger.info("Вхід виконано, а токена в адресі немає — прошу ще раз")
                reopens += 1
                stray_since = None
                await window.open_tab(url)
        else:
            stray_since = None
        await asyncio.sleep(POLL_SECONDS)


async def browser_login(
    *,
    client_id: str,
    browser_path: str | Path,
    say: Callable[[str], None],
    announce: Callable[[], None],
    poll: Callable[[], bool],
) -> str:
    """Повний цикл входу. Повертає access_token.

    `poll` забирає команди людини: True — «спробуй ще раз», виняток — програму
    зупиняють. Після невдачі чекаємо саме на людину, а не повторюємо за
    таймером: вікно, що вискакує кожні пів хвилини, гірше за одне повідомлення.
    """
    url = authorize_url(client_id)
    while True:
        announce()
        window: LoginWindow | None = None
        try:
            window = LoginWindow(find_browser(str(browser_path)))
            await window.open(url)
            if token := await _wait_token(window, url, poll):
                logger.info("Токен доступу отримано")
                return token
            say(t("login_closed", button=t("reload_inventory")))
        except BrowserException as error:
            logger.warning(f"Вікно входу не відкрилось: {error}")
            say(str(error))
            say(t("login_retry", button=t("reload_inventory")))
        finally:
            if window is not None:
                await window.close()
        while True:
            if poll():
                break
            await asyncio.sleep(POLL_SECONDS)
