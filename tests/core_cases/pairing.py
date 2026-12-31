"""Довірені пристрої: повторне використання коду, перезапуск і відкликання сесій."""

from __future__ import annotations

import asyncio
import base64
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest.mock import patch

import aiohttp
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from core.device_pairing import DevicePairing
from core.device_relay import AAD, DeviceRelay, encrypt_address, relay_topic
from core.web_panel import COOKIE, WebPanel
from notify.telegram import TelegramNotifier
from tests.core_cases.support import check, miner


def pairing_checks() -> None:
    with TemporaryDirectory() as folder:
        path = Path(folder) / "devices.json"
        devices = DevicePairing(path)
        url = "https://pairing.tunnl.gg"
        code = devices.invite(url).split("|")[-1]
        check("Прив’язування: код діє п’ять хвилин", 299 <= devices.invite_seconds_left <= 300)
        for bad, origin in (("x" * 43, url), (code, "https://other.tunnl.gg")):
            try:
                devices.redeem(bad, "Phone", origin)
            except PermissionError:
                check("Прив’язування: невірний код чи адреса відхилені", True)
            else:
                check("Прив’язування: невірний код чи адреса відхилені", False)
        identity, token = devices.redeem(code, "Phone", url)
        credential = identity + "." + token
        check("Прив’язування: запрошення витрачено", not devices.invite_seconds_left)
        try:
            devices.redeem(code, "Second", url)
        except PermissionError:
            check("Прив’язування: повторний обмін заборонено", True)
        else:
            check("Прив’язування: повторний обмін заборонено", False)
        check("Пристрої: ключ керування не записаний відкрито", token not in path.read_text())
        check("Пристрої: список не містить ключів", set(devices.list_devices()[0])
              == {"id", "name", "created_at"})
        restored = DevicePairing(path)
        check("Пристрої: довіра переживає перезапуск",
              restored.authenticate(credential) == identity)
        check("Пристрої: чужий ключ відхилено",
              not restored.authenticate(identity + "." + "x" * 43))
        code = restored.invite(url).split("|")[-1]
        with patch("core.device_pairing.monotonic", return_value=monotonic() + 301):
            try:
                restored.redeem(code, "Late", url)
            except PermissionError:
                check("Прив’язування: прострочений код відхилено", True)
            else:
                check("Прив’язування: прострочений код відхилено", False)
        old_invitation = restored.invite(url)
        old = old_invitation.split("|")[-1]
        new_invitation = restored.invite(url)
        new = new_invitation.split("|")[-1]
        check("Прив’язування: старе вікно бачить, що його код скасовано",
              restored.invitation_seconds(old_invitation) == 0)
        restored.cancel_invite(old_invitation)
        check("Прив’язування: закриття старого вікна не скасовує код Telegram",
              restored.invitation_seconds(new_invitation) > 0)
        try:
            restored.redeem(old, "Old", url)
        except PermissionError:
            check("Прив’язування: новий код скасовує попередній", True)
        else:
            check("Прив’язування: новий код скасовує попередній", False)
        second, second_token = restored.redeem(new, "Second", url)
        key = restored.relay_keys()[identity]
        envelope = encrypt_address(key, url)
        ciphertext = base64.urlsafe_b64decode(envelope[6:] + "=" * (-len(envelope[6:]) % 4))
        payload = AESGCM(base64.urlsafe_b64decode(key + "=")).decrypt(
            ciphertext[:12], ciphertext[12:], AAD)
        check("Пошук: адреса зашифрована",
              url not in envelope and json.loads(payload)["url"] == url)
        check("Пошук: шифротекст не містить ключів керування", token not in envelope)
        try:
            AESGCM(base64.urlsafe_b64decode(key + "=")).decrypt(
                ciphertext[:12], ciphertext[12:-1] + bytes([ciphertext[-1] ^ 1]), AAD)
        except Exception:
            check("Пошук: підміну шифротексту відхилено", True)
        else:
            check("Пошук: підміну шифротексту відхилено", False)
        check("Пошук: окремі канали для телефонів", relay_topic(key)
              != relay_topic(restored.relay_keys()[second]))
        restored.revoke(identity)
        check("Пристрої: відкликання переживає перезапуск",
              not DevicePairing(path).authenticate(credential))
        check("Пристрої: інший телефон лишається довіреним",
              restored.authenticate(second + "." + second_token) == second)
        for number in range(9):
            code = restored.invite(url).split("|")[-1]
            restored.redeem(code, f"Phone {number}", url)
        try:
            restored.invite(url)
        except ValueError:
            check("Пристрої: ліміт десять не перевищується", True)
        else:
            check("Пристрої: ліміт десять не перевищується", False)
        path.write_text('{"version":1,"devices":[{}]}')
        try:
            DevicePairing(path).list_devices()
        except ValueError:
            check("Пристрої: пошкоджене сховище не замінюється порожнім", True)
        else:
            check("Пристрої: пошкоджене сховище не замінюється порожнім", False)

    async def scenario(folder):
        twitch = miner()
        twitch.settings.web_panel = {"enabled": True, "lan": False, "internet": False, "port": 8765}
        panel = WebPanel(twitch, state_dir=Path(folder))
        async def idle():
            await asyncio.Event().wait()
        with patch.object(panel.device_relay, "run", idle):
            await panel.start(port=0)
        panel.tunnel.url = "https://pairing.tunnl.gg"
        base = panel.urls[0]
        headers = {"Host": "pairing.tunnl.gg", "Origin": panel.public_url,
                   "X-Forwarded-Proto": "https"}
        try:
            async with aiohttp.ClientSession() as client:
                async def post(path, body=None, **extra):
                    return await client.post(base + path, json=body or {},
                                             headers={**headers, **extra})
                response = await post("/api/device/session")
                check("HTTP пристрою: без ключа доступ заборонений", response.status == 401)
                invite = panel.invite_device().split("|")[-1]
                response = await post("/api/device/pair", {"code": invite, "name": "Test phone"})
                check("HTTP пристрою: одноразовий код прийнято", response.status == 200)
                pair = await response.json()
                check("HTTP пристрою: тільки власні ключі",
                      set(pair) == {"id", "token", "relay_key"})
                response = await post("/api/device/pair", {"code": invite, "name": "Again"})
                check("HTTP пристрою: повторення коду заборонено", response.status == 401)
                bearer = "Bearer " + pair["id"] + "." + pair["token"]
                response = await post("/api/device/session", Authorization=bearer)
                check("HTTP пристрою: власний ключ відновлює сесію", response.status == 200)
                cookie = response.cookies[COOKIE]
                check("HTTP пристрою: cookie Secure HttpOnly Strict", cookie["secure"]
                      and cookie["httponly"] and cookie["samesite"] == "Strict")
                state_headers = {**headers, "Cookie": f"{COOKIE}={cookie.value}"}
                async with client.get(base + "/api/state", headers=state_headers) as state:
                    check("HTTP пристрою: сесія читає інвентар", state.status == 200)
                    check("HTTP пристрою: ключів немає в інвентарі",
                          pair["token"] not in await state.text())
                panel.revoke_device(pair["id"])
                async with client.get(base + "/api/state", headers=state_headers) as state:
                    check("HTTP пристрою: відкликання негайно закриває cookie", state.status == 401)
                response = await post("/api/device/session", Authorization=bearer)
                check("HTTP пристрою: відкликаний ключ заборонений", response.status == 401)
                response = await client.post(base + "/api/device/pair", json={},
                                             headers={"Origin": base})
                check("HTTP пристрою: прив’язування вимагає HTTPS-тунель", response.status == 403)
                for _ in range(4):
                    response = await post("/api/device/session")
                check("HTTP пристрою: підбір ключів обмежено", response.status == 429)

            sent, issued = [], []
            def invite():
                value = panel.invite_device()
                issued.append(value)
                return value
            async def send(text, **_kw):
                sent.append(text)
            twitch.settings.telegram["chat_ids"] = [111, -222]
            twitch.settings.telegram["allow_control"] = True
            tg = TelegramNotifier(twitch, device_invite=invite)
            tg.send = send
            await tg._handle_command(999, "/pair")
            await tg._handle_command(-222, "/pair")
            check("Telegram /pair: чужі й групові чати не отримують код", not sent and not issued)
            await tg._handle_command(111, "/pair")
            check("Telegram /pair: власник отримує код без ПК", issued[0] in sent[-1])
            twitch.settings.telegram["allow_control"] = False
            before = len(issued)
            await tg._handle_command(111, "/pair")
            check("Telegram /pair: заборона керування діє", len(issued) == before)
        finally:
            await panel.close()
        check("HTTP пристрою: stop скасовує запрошення й worker",
              not panel.devices.invite_seconds_left and panel._relay_task is None)

    with TemporaryDirectory() as folder:
        asyncio.run(scenario(folder))


def relay_checks() -> None:
    async def scenario(folder):
        devices = DevicePairing(Path(folder) / "devices.json")
        url = ["https://first.tunnl.gg"]
        code = devices.invite(url[0]).split("|")[-1]
        identity, _ = devices.redeem(code, "Phone", url[0])
        relay = DeviceRelay(devices, lambda: url[0])
        requests = []
        status = [200]
        class Response:
            async def __aenter__(self):
                self.status = status[0]
                return self
            async def __aexit__(self, *_args):
                pass
            async def read(self):
                return b"{}"
        class Session:
            def post(self, target, **kwargs):
                requests.append((target, kwargs))
                return Response()
        session = Session()
        await relay.publish(session)
        check("Пошук: перша адреса публікується", len(requests) == 1)
        await relay.publish(session)
        check("Пошук: немає зайвих публікацій кожні п’ять секунд", len(requests) == 1)
        url[0] = "https://changed.tunnl.gg"
        await relay.publish(session)
        check("Пошук: новий тунель публікується автоматично", len(requests) == 2)
        key = devices.relay_keys()[identity]
        message = requests[-1][1]["data"][6:]
        data = base64.urlsafe_b64decode(message + "=" * (-len(message) % 4))
        decoded = AESGCM(base64.urlsafe_b64decode(key + "=")).decrypt(data[:12], data[12:], AAD)
        check("Пошук: телефон розшифровує нову адресу", json.loads(decoded)["url"] == url[0])
        url[0] = "https://retry.tunnl.gg"
        status[0] = 429
        await relay.publish(session)
        await relay.publish(session)
        check("Пошук: 429 дає паузу замість шторму", len(requests) == 3 and bool(relay.error))
        devices.revoke(identity)
        await relay.publish(session)
        check("Пошук: відкликаному телефону більше не публікується адреса", not relay._published)
    with TemporaryDirectory() as folder:
        asyncio.run(scenario(folder))
