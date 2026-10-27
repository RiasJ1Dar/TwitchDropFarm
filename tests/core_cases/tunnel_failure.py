"""Збій Cloudflare залишає захищену локальну панель, скасування прибирає все."""

from __future__ import annotations

import asyncio
import socket
from unittest.mock import patch

import aiohttp

from core.web_panel import WebPanel
from tests.core_cases.support import check, miner


def tunnel_failure_checks() -> None:
    async def scenario():
        twitch = miner()
        twitch.settings.web_panel = {
            "enabled": True,
            "lan": False,
            "internet": True,
            "port": 8765,
        }
        panel = WebPanel(twitch)
        try:
            async def failed(_port):
                panel.tunnel.error = "TimeoutError: API TCP"
                raise TimeoutError("API TCP")
            with patch.object(panel.tunnel, "start", failed):
                await panel.start(port=0)
            check("Cloudflare timeout не закриває локальний сервер", panel.running)
            check("Після timeout немає публічного доступу", not panel.public_url)
            check(
                "Без публічної адреси не видається код discovery",
                panel.connection_info() == ("", ""),
            )
            check("Причина timeout залишається видимою", panel.error == "TimeoutError: API TCP")
            base, old_code = panel.urls[0], panel.code
            async with aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True)) as client:
                async with client.get(base + "/api/state") as response:
                    check("Локальний стан після timeout усе ще захищений", response.status == 401)
                async with client.post(
                    base + "/api/pair", json={"code": old_code}, headers={"Origin": base}
                ) as response:
                    check("Після timeout можна сполучити локальний клієнт", response.status == 200)
                async with client.get(base + "/api/state") as response:
                    check("Сполучений локальний клієнт читає стан", response.status == 200)
                old_cookie = next(iter(client.cookie_jar)).value

            async def recovered(_port):
                panel.tunnel.url = "https://recovered.tunnl.gg"
                panel.tunnel.error = ""

            with patch.object(panel.tunnel, "start", recovered):
                await panel.start(port=0)
            check("Повторний запуск очищає помилку тунелю", panel.error == "")
            check(
                "Відновлений тунель видає нові дані підключення",
                panel.connection_info() == (panel.public_url, panel.code)
                and panel.code != old_code,
            )
            check("Перезапуск відкликає попередні сесії", old_cookie not in panel._sessions)
            await panel.stop()
            check(
                "Stop після timeout звільняє сервер і код",
                not panel.running and not panel.port and not panel.code,
            )
            entered = asyncio.Event()

            async def pending(_port):
                entered.set()
                await asyncio.Future()

            with patch.object(panel.tunnel, "start", pending):
                task = asyncio.create_task(panel.start(port=0))
                await asyncio.wait_for(entered.wait(), 1)
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    check("Скасування запуску не проковтнуто", True)
                else:
                    check("Скасування запуску не проковтнуто", False)
            check("Скасування прибирає локальний сервер", not panel.running and not panel.code)
            with socket.socket() as occupied:
                occupied.bind(("127.0.0.1", 0))
                occupied.listen()
                try:
                    await panel.start(port=occupied.getsockname()[1])
                except OSError:
                    check("Зайнятий локальний порт залишається явною помилкою", True)
                else:
                    check("Зайнятий локальний порт залишається явною помилкою", False)
            check("Зайнятий порт не залишає AppRunner", not panel.running and not panel.code)
            twitch.settings.web_panel["enabled"] = False
            await panel.start()
            check(
                "Вимкнення панелі очищає попередню помилку", not panel.running and not panel.error
            )
        finally:
            await panel.close()

    asyncio.run(scenario())
