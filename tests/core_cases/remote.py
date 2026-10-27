"""Реальні HTTP-межі панелі та публікація адреси без справжніх Telegram-повідомлень."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time
from types import SimpleNamespace
from unittest.mock import patch

import aiohttp

from core.config import VERSION
from core.events import CommandType
from core.web_panel import COOKIE, WebPanel
from notify.remote_discovery import MARKER, RemoteDiscovery
from notify.telegram import TelegramNotifier
from tests.core_cases.support import check, miner


def remote_checks() -> None:
    async def scenario():
        twitch = miner()
        twitch.settings.web_panel = {"enabled": True, "lan": False, "internet": False, "port": 8765}
        object.__setattr__(twitch.settings, "save", lambda: None)
        twitch.settings.telegram["bot_token"] = "SECRET-DO-NOT-EXPOSE"
        twitch.settings.telegram["chat_ids"] = [111]
        twitch.settings.telegram["allow_control"] = True
        commands = []
        twitch.control = SimpleNamespace(send=commands.append)
        panel = WebPanel(twitch)
        await panel.start(port=0)
        base = panel.urls[0]
        try:
            async with aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True)) as client:

                async def get(path, **kw):
                    return await client.get(base + path, **kw)

                async def post(path, body, **kw):
                    return await client.post(base + path, json=body, headers={"Origin": base}, **kw)

                response = await get("/api/state")
                check("HTTP: стан без авторизації заборонено", response.status == 401)
                with (
                    TemporaryDirectory() as temporary,
                    patch("core.web_panel.APP_DIR", Path(temporary)),
                ):
                    filename = f"TwitchDropFarm-Remote-{VERSION}.apk"
                    folder = Path(temporary) / "android"
                    folder.mkdir()
                    apk = folder / filename
                    apk.write_bytes(b"APK-without-secrets")
                    response = await get("/download/android.apk")
                    check("APK: завантаження до сполучення", response.status == 200
                          and await response.read() == b"APK-without-secrets")
                    check("APK: тип і назва пакета", response.content_type
                          == "application/vnd.android.package-archive"
                          and response.headers.get("Content-Disposition")
                          == f'attachment; filename="{filename}"')
                    response = await get("/download/settings.json")
                    check("APK: довільні файли недоступні", response.status == 404)
                    apk.unlink()
                    response = await get("/download/android.apk")
                    check("APK: відсутній пакет повертає 404", response.status == 404)
                    source_folder = Path(temporary) / "dist" / "android"
                    source_folder.mkdir(parents=True)
                    (source_folder / filename).write_bytes(b"source-APK")
                    response = await get("/download/android.apk")
                    check("APK: шлях у вихідному дереві", response.status == 200
                          and await response.read() == b"source-APK")
                response = await get("/", headers={"Host": "evil.example"})
                check("HTTP: DNS rebinding Host відхилено", response.status == 403)
                response = await client.post(
                    base + "/api/pair",
                    json={"code": panel.code},
                    headers={"Origin": "https://evil.example"},
                )
                check("HTTP: сторонній Origin відхилено", response.status == 403)
                response = await post("/api/pair", {"code": "wrong"})
                check("HTTP: неправильний код відхилено", response.status == 401)
                response = await post("/api/pair", {"code": panel.code})
                check("HTTP: правильний код дає сесію", response.status == 200)
                cookie = response.cookies[COOKIE]
                check(
                    "HTTP: cookie HttpOnly і SameSite Strict",
                    bool(cookie["httponly"]) and cookie["samesite"] == "Strict",
                )
                response = await get("/api/state")
                body = await response.text()
                check("HTTP: стан доступний після сполучення", response.status == 200)
                check("HTTP: секрети не потрапляють у стан", "SECRET-DO-NOT-EXPOSE" not in body)
                check(
                    "HTTP: відповідь без кешування",
                    response.headers.get("Cache-Control") == "no-store",
                )
                check(
                    "HTTP: CSP забороняє зовнішні джерела",
                    "default-src 'self'" in response.headers.get("Content-Security-Policy", ""),
                )
                response = await post("/api/command", {"command": "pause"})
                check(
                    "HTTP: команда йде в ControlBus",
                    response.status == 202 and commands[-1].type is CommandType.PAUSE,
                )
                for bad in (
                    {"command": []},
                    {"command": "quit"},
                    {"command": "switch", "argument": 1},
                ):
                    response = await post("/api/command", bad)
                    check("HTTP: некоректна команда відхиляється без 500", response.status == 400)
                old = twitch.settings.idle_channels[:]
                response = await post(
                    "/api/preferences",
                    {
                        "idle_enabled": True,
                        "idle_channels": ["abc"],
                        "farm_schedule": {
                            "enabled": True,
                            "days": [0],
                            "start": "bad",
                            "end": "22:00",
                        },
                    },
                )
                check(
                    "HTTP: невдала валідація не змінює частину налаштувань",
                    response.status == 400 and twitch.settings.idle_channels == old,
                )
                response = await post(
                    "/api/preferences",
                    {
                        "idle_enabled": True,
                        "idle_channels": ["AbC", "abc"],
                        "farm_schedule": {
                            "enabled": True,
                            "days": [0],
                            "start": "08:00",
                            "end": "22:00",
                        },
                    },
                )
                check(
                    "HTTP: валідні налаштування прийнято",
                    response.status == 202 and twitch.settings.idle_channels == ["abc"],
                )
                check(
                    "HTTP: обидві політики отримують команди",
                    [c.type for c in commands[-2:]]
                    == [CommandType.IDLE_CHANGED, CommandType.SCHEDULE_CHANGED],
                )
                response = await client.post(
                    base + "/api/command",
                    data="{",
                    headers={"Origin": base, "Content-Type": "application/json"},
                )
                check("HTTP: зламаний JSON повертає 400", response.status == 400)
                response = await post("/api/logout", {})
                check("HTTP: вихід успішний", response.status == 200)
                response = await get("/api/state")
                check("HTTP: cookie після виходу відкликано", response.status == 401)
                for _ in range(7):
                    response = await post("/api/pair", {"code": "wrong"})
                check("HTTP: підбір коду обмежено", response.status == 429)
                response = await get("/api/meta")
                metadata = await response.json()
                check(
                    "HTTP: локалізації передаються без невідомих ключів",
                    all(key != value for key, value in metadata["labels"].items()),
                )
                response = await get("/app.js")
                check("HTTP: упакований frontend доступний", response.status == 200)
        finally:
            await panel.close()
        check("HTTP: закриття очищає коди й сесії", not panel.code and not panel._sessions)

        info = ["https://test-one.tunnl.gg", "abcdEFGH0123_-45"]
        sent, pinned, calls = {}, {}, []
        next_id = 0
        fail_pin = True

        async def api(method, **payload):
            nonlocal next_id, fail_pin
            calls.append(method)
            chat_id = payload.get("chat_id", 111)
            if method == "getMe":
                return {"id": 77}
            if method == "getChat":
                return {"id": chat_id, "type": "private", "pinned_message": pinned.get(chat_id)}
            if method == "sendMessage":
                next_id += 1
                sent[next_id] = {"message_id": next_id, "text": payload["text"], "from": {"id": 77}}
                return sent[next_id]
            if method == "editMessageText":
                sent[payload["message_id"]]["text"] = payload["text"]
                return sent[payload["message_id"]]
            if method == "pinChatMessage":
                if fail_pin:
                    fail_pin = False
                    return None
                pinned[chat_id] = sent[payload["message_id"]]
                return True
            raise AssertionError(method)

        discovery = RemoteDiscovery(api, lambda: tuple(info))
        await discovery.publish([111, -222], enabled=True)
        await discovery.publish([111], enabled=True)
        check("APK discovery: збій pin не дублює повідомлення", next_id == 1 and 111 in pinned)
        check("APK discovery: жодного getUpdates", "getUpdates" not in calls)
        record = json.loads(pinned[111]["text"][len(MARKER) :])
        check(
            "APK discovery: адреса й код передані",
            record["url"] == info[0] and record["code"] == info[1],
        )
        check(
            "APK discovery: запис має короткий строк дії",
            time() < record["expires"] <= time() + 121,
        )
        info[0] = "https://test-two.tunnl.gg"
        await discovery.publish([111], enabled=True)
        check(
            "APK discovery: зміна адреси редагує один запис",
            next_id == 1 and info[0] in pinned[111]["text"],
        )
        restored = RemoteDiscovery(api, lambda: tuple(info))
        await restored.publish([111], enabled=True)
        check("APK discovery: перезапуск використовує той самий запис", next_id == 1)
        await restored.publish([], enabled=False)
        record = json.loads(pinned[111]["text"][len(MARKER) :])
        check(
            "APK discovery: вимкнення відкликає адресу та код",
            record == {"url": "", "code": "", "expires": 0},
        )
        tg = TelegramNotifier(twitch, panel_link=lambda: tuple(info))
        delivered = []

        async def send(text, **kw):
            delivered.append(text)

        tg.send = send
        await tg._handle_command(999, "/tunnel")
        check("Telegram: чужому чату адресу не видано", not delivered)
        await tg._handle_command(111, "/tunnel")
        check("Telegram: власник отримує актуальну адресу", info[0] in delivered[-1])
        twitch.settings.telegram["allow_control"] = False
        before = len(delivered)
        await tg._handle_command(111, "/tunnel")
        check("Telegram: заборона керування закриває /tunnel", len(delivered) == before)

    asyncio.run(scenario())
