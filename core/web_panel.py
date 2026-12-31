"""Веб-інтерфейс тієї самої шини команд; токени Twitch/Telegram сюди не потрапляють."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import secrets
import socket
import sys
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from aiohttp import web

from core.campaigns import GROUPS, campaign_snapshot, group_of
from core.config import APP_DIR, STATE_DIR, VERSION
from core.device_pairing import DevicePairing
from core.device_relay import DeviceRelay
from core.events import (
    Command,
    CommandType,
    DropClaimed,
    DropProgress,
    Event,
    ProgressStalled,
    StatusChanged,
    WatchingChanged,
    WatchUncounted,
)
from core.festive import season
from core.i18n import t
from core.idle import normalize_channels
from core.schedule import FarmSchedule
from core.tunnel import QuickTunnel

if TYPE_CHECKING:
    from core.client import MinerClient
    from core.model import Campaign
    from core.settings import WebPanelConfig

log = logging.getLogger("TwitchDrops")
COOKIE = "tdf_panel"
SESSION_SECONDS = 12 * 60 * 60
COMMANDS = {
    "pause": CommandType.PAUSE,
    "resume": CommandType.RESUME,
    "reload": CommandType.RELOAD,
    "switch": CommandType.SWITCH,
}
LABELS: tuple[str, ...] = (
    "panel_title",
    "panel_code",
    "panel_connect",
    "panel_disconnect",
    "panel_invalid_code",
    "panel_connection_lost",
    "panel_updated",
    "panel_logs",
    "panel_history",
    "panel_channel",
    "panel_no_channel",
    "panel_sent",
    "panel_settings",
    "panel_save",
    "panel_switch",
    "panel_online",
    "panel_offline",
    "pause",
    "resume",
    "schedule_title",
    "schedule_enabled",
    "schedule_start",
    "schedule_end",
    "idle_title",
    "idle_enabled",
    "idle_hint",
    "idle_progress",
    "weekday_mon",
    "weekday_tue",
    "weekday_wed",
    "weekday_thu",
    "weekday_fri",
    "weekday_sat",
    "weekday_sun",
    "tab_inventory",
)
LABELS += ("panel_reload", "panel_rate_limit", "panel_bad_settings", "panel_schedule_hint")
# Ті самі слова, що й у вікні програми: панель показує те саме.
LABELS += (
    "tab_mining", "tab_settings", "log", "panel_connection", "farming_now", "drop_unknown",
    "no_game", "farm_going", "farm_stalled", "farm_uncounted", "farm_paused", "farm_idle",
    "eta_at", "inv_min", "minutes_left_short", "hours_left_short", "hours_minutes_short",
    "days_left_short", "growing_line", "growing_more", "soon_title", "ending_title",
    "soon_empty", "festive_greeting", "claimed_today", "inv_past", "inv_done", "inv_soon",
    "inv_group_all",
    *(f"inv_group_{name}" for name in GROUPS),
)
# Скільки дроп лишається «зараз фармимо» без нового прогресу — як у вікні.
GROWING_WINDOW = 3 * 60


class PanelState:
    """Проєкція для екрана; рішення й зміни стану залишаються у Miner."""

    def __init__(self, client: MinerClient) -> None:
        self.client = client
        self.status = ""
        self.logs: deque[dict[str, str]] = deque(maxlen=100)
        self.farm = "idle"
        self.growing: dict[str, tuple[float, DropProgress]] = {}
        # Кольори вікна; без вікна (консоль, сервер) панель має власні.
        self.palette: dict[str, str] = {}
        self.rewards = [
            dict(row) for row in client.history.entries()[-100:] if row.get("kind") == "drop"
        ]

    def on_event(self, event: Event) -> None:
        if isinstance(event, StatusChanged):
            self.status = event.text
            if not self.logs or self.logs[-1]["text"] != event.text:
                self._log(event, event.text)
        elif isinstance(event, WatchingChanged):
            self.farm = "going" if event.channel else "idle"
            if event.channel is None or event.channel.idle:
                self.growing.clear()
        elif isinstance(event, DropProgress):
            self.farm = "going"
            self.growing[event.drop_name] = (monotonic(), event)
        elif isinstance(event, ProgressStalled):
            self.farm = "stalled"
            why = (t("stall_else", name=event.counted_elsewhere)
                   if event.counted_elsewhere else t("stall_manual"))
            self._log(event, t("stall_log", minutes=event.minutes_without_progress,
                               channel=event.channel_name, why=why), "err")
        elif isinstance(event, WatchUncounted):
            self.farm = "uncounted"
            self._log(event, t("uncounted_log", channel=event.channel_name), "err")
        elif isinstance(event, DropClaimed):
            self.growing.pop(event.drop_name, None)
            self._log(event, t("claimed_log", rewards=event.rewards, game=event.game), "ok")
            self.rewards.append(
                {
                    "at": event.at.astimezone().isoformat(),
                    "game": event.game,
                    "drop": event.drop_name,
                    "rewards": event.rewards,
                }
            )
            self.rewards = self.rewards[-100:]

    def _log(self, event: Event, text: str, tone: str = "") -> None:
        self.logs.append({"at": event.at.astimezone().isoformat(), "text": text, "tone": tone})

    def _farm_state(self) -> str:
        """Мітка вікна: чи є сенс, а не чим зайнятий цикл."""
        if self.client.paused:
            return "paused"
        return self.farm if self.client.current_channel else "idle"

    def _growing(self) -> list[dict[str, Any]]:
        """Що справді просувається; найближче до завершення — першим."""
        now = monotonic()
        for name, (at, _event) in list(self.growing.items()):
            if now - at > GROWING_WINDOW:
                del self.growing[name]
        rows = [event for _at, event in self.growing.values()]
        rows.sort(key=lambda e: e.required_minutes - e.current_minutes)
        return [
            {"name": e.drop_name, "game": e.game, "campaign": e.campaign,
             "minutes": e.current_minutes, "required": e.required_minutes}
            for e in rows
        ]

    @staticmethod
    def _standing(campaign: Campaign) -> dict[str, Any]:
        view = campaign_snapshot(campaign)
        return {"group": group_of(view), "active": view.active,
                "taken": view.claimed_drops, "total": view.total_drops}

    def snapshot(self) -> dict[str, Any]:
        client = self.client
        channel = client.current_channel
        active = client.active_campaign() if not client.idle_viewing else None
        drop = active.next_drop if active is not None else None
        campaigns = [
            {
                "name": c.name,
                "game": c.game.name,
                "ends_at": c.closes_at.isoformat(),
                **self._standing(c),
                "drops": [
                    {
                        "name": d.name,
                        "minutes": d.counted_minutes,
                        "required": d.required_minutes,
                        "claimed": d.taken,
                    }
                    for d in c.all_drops
                ],
            }
            for c in client.campaigns
        ]
        return {
            "version": VERSION,
            "at": datetime.now(timezone.utc).isoformat(),
            "status": self.status,
            "farm": self._farm_state(),
            "growing": self._growing(),
            "palette": self.palette,
            "festive": client.settings.festive and season(),
            "rainbow": client.settings.progress_style == "rainbow",
            "paused": client.paused,
            "offline": client.offline,
            "idle": client.idle_viewing,
            "channel": (
                {
                    "name": channel.name,
                    "game": channel.game.name if channel.game else "",
                    "title": channel.stream.title if channel.stream else "",
                }
                if channel
                else None
            ),
            "drop": (
                {
                    "name": drop.name,
                    "minutes": drop.counted_minutes,
                    "required": drop.required_minutes,
                }
                if drop
                else None
            ),
            "campaigns": campaigns,
            "logs": list(self.logs),
            # Тільки явні поля, без user ID, cookies, файлових шляхів чи токенів.
            "history": [
                {key: row.get(key, "") for key in ("at", "game", "drop", "rewards")}
                for row in self.rewards
            ],
            "preferences": {
                "idle_enabled": client.settings.idle_enabled,
                "idle_channels": client.settings.idle_channels,
                "farm_schedule": client.settings.farm_schedule,
            },
        }


class WebPanel:
    def __init__(self, client: MinerClient, *, state_dir: Path = STATE_DIR) -> None:
        self.client = client
        self.state = PanelState(client)
        self._unsubscribe = client.events.subscribe(self.state.on_event)
        self.code = ""
        self.port = 0
        self._error = ""
        self.urls: list[str] = []
        self.tunnel = QuickTunnel(state_dir=state_dir)
        self.devices = DevicePairing(state_dir / "remote-devices.json")
        self.device_relay = DeviceRelay(self.devices, lambda: self.public_url)
        self._relay_task: asyncio.Task[None] | None = None
        self._runner: web.AppRunner | None = None
        self._hosts: set[str] = set()
        self._sessions: dict[str, float] = {}
        self._session_devices: dict[str, str] = {}
        self._attempts: dict[str, deque[float]] = {}
        self._lock = asyncio.Lock()

    @property
    def running(self) -> bool:
        return self._runner is not None

    @property
    def public_url(self) -> str:
        return self.tunnel.url

    @property
    def error(self) -> str:
        return self._error or self.tunnel.error

    def connection_info(self) -> tuple[str, str]:
        return (self.public_url, self.code) if self.running and self.public_url else ("", "")

    def invite_device(self) -> str:
        if not self.running or not self.public_url:
            raise ValueError("Public HTTPS panel required")
        return self.devices.invite(self.public_url)

    def revoke_device(self, identity: str) -> None:
        self.devices.revoke(identity)
        for token, owner in list(self._session_devices.items()):
            if owner == identity:
                self._sessions.pop(token, None)
                del self._session_devices[token]

    @staticmethod
    def validate_config(config: dict[str, Any]) -> None:
        if (
            set(config) != {"enabled", "lan", "internet", "port"}
            or any(type(config[k]) is not bool for k in ("enabled", "lan", "internet"))
            or type(config["port"]) is not int
            or not 1024 <= config["port"] <= 65535
        ):
            raise ValueError("panel_config")

    async def configure(self, config: WebPanelConfig) -> None:
        self.validate_config(dict(config))
        self.client.settings.web_panel = dict(config)
        self.client.settings.save()
        await self.start()

    async def start(self, *, port: int | None = None) -> None:
        async with self._lock:
            await self._stop()
            self._error = ""
            config = self.client.settings.web_panel
            self.validate_config(dict(config))
            if not config["enabled"]:
                return
            self.code = secrets.token_urlsafe(12)
            app = web.Application(client_max_size=16 * 1024, middlewares=[self._guard])
            app.add_routes(
                [
                    web.get("/", self._index),
                    web.get("/app.js", self._asset),
                    web.get("/style.css", self._asset),
                    web.get("/download/android.apk", self._android_apk),
                    web.get("/api/meta", self._meta),
                    web.post("/api/pair", self._pair),
                    web.post("/api/device/pair", self._device_pair),
                    web.post("/api/device/session", self._device_session),
                    web.post("/api/logout", self._logout),
                    web.get("/api/state", self._state),
                    web.post("/api/command", self._command),
                    web.post("/api/preferences", self._preferences),
                ]
            )
            runner = web.AppRunner(app, access_log=None)
            await runner.setup()
            self._runner = runner
            try:
                site = web.TCPSite(
                    runner,
                    "0.0.0.0" if config["lan"] else "127.0.0.1",  # noqa: S104 — явний дозвіл LAN
                    config["port"] if port is None else port,
                )
                await site.start()
                self.port = runner.addresses[0][1]
                hosts = {"127.0.0.1", "localhost"}
                if config["lan"]:
                    hosts.update(
                        str(info[4][0])
                        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)
                    )
                self._hosts = {f"{host}:{self.port}" for host in hosts}
                self.urls = [f"http://127.0.0.1:{self.port}"]
                self.urls.extend(
                    f"http://{host}:{self.port}"
                    for host in sorted(hosts)
                    if host not in ("127.0.0.1", "localhost")
                )
                self._relay_task = asyncio.create_task(self.device_relay.run())
                if config["internet"]:
                    try:
                        await self.tunnel.start(self.port)
                    except Exception:
                        # Помилка й відновлення зберігаються в одному місці — QuickTunnel.
                        log.exception("HTTPS-тунель недоступний; локальна панель працює")
            except BaseException as exc:
                self._error = f"{type(exc).__name__}: {exc}"
                await self._stop()
                raise

    async def stop(self) -> None:
        async with self._lock:
            await self._stop()

    async def _stop(self) -> None:
        relay_task, self._relay_task = self._relay_task, None
        if relay_task is not None:
            relay_task.cancel()
            try:
                await relay_task
            except asyncio.CancelledError:
                pass
        await self.tunnel.stop()
        self.devices.cancel_invite()
        self._session_devices.clear()
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None
        self._sessions.clear()
        self._attempts.clear()
        self._hosts.clear()
        self.code = ""
        self.urls = []
        self.port = 0

    async def close(self) -> None:
        await self.stop()
        self._unsubscribe()

    def _public_request(self, request: web.Request) -> bool:
        return bool(
            self.public_url
            and request.host == urlsplit(self.public_url).netloc
            and request.remote in ("127.0.0.1", "::1")
        )

    @web.middleware
    async def _guard(self, request: web.Request, handler: Any) -> web.StreamResponse:
        public = self._public_request(request)
        if request.host not in self._hosts and not public:
            raise web.HTTPForbidden()
        try:
            peer = ipaddress.ip_address(request.remote or "")
        except ValueError:
            raise web.HTTPForbidden() from None
        if not peer.is_private and not peer.is_loopback:
            raise web.HTTPForbidden()
        if public and request.headers.get("X-Forwarded-Proto") != "https":
            raise web.HTTPForbidden()
        if request.method == "POST":
            origin = ("https" if public else request.scheme) + "://" + request.host
            if request.headers.get("Origin") != origin:
                raise web.HTTPForbidden()
            if request.content_type != "application/json":
                raise web.HTTPUnsupportedMediaType()
        if request.path.startswith("/api/") and request.path not in (
            "/api/pair", "/api/meta", "/api/device/pair", "/api/device/session",
        ):
            token = request.cookies.get(COOKIE, "")
            if self._sessions.get(token, 0) <= monotonic():
                self._sessions.pop(token, None)
                raise web.HTTPUnauthorized()
        try:
            response = await handler(request)
        except json.JSONDecodeError:
            raise web.HTTPBadRequest() from None
        response.headers.update(
            {
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                "X-Frame-Options": "DENY",
                "Referrer-Policy": "no-referrer",
                "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; "
                "object-src 'none'; base-uri 'none'; form-action 'self'",
            }
        )
        return response

    async def _index(self, _request: web.Request) -> web.StreamResponse:
        return web.FileResponse(self._web_root() / "index.html")

    async def _asset(self, request: web.Request) -> web.StreamResponse:
        return web.FileResponse(self._web_root() / request.path.lstrip("/"))

    async def _android_apk(self, _request: web.Request) -> web.StreamResponse:
        # APK не містить секретів; його можна встановити до сполучення з панеллю.
        filename = f"TwitchDropFarm-Remote-{VERSION}.apk"
        for folder in (APP_DIR / "android", APP_DIR / "dist" / "android"):
            path = folder / filename
            if path.is_file():
                return web.FileResponse(path, headers={
                    "Content-Type": "application/vnd.android.package-archive",
                    "Content-Disposition": f'attachment; filename="{filename}"',
                })
        raise web.HTTPNotFound()

    @staticmethod
    def _web_root() -> Path:
        return Path(getattr(sys, "_MEIPASS", APP_DIR)) / "webui"

    async def _meta(self, _request: web.Request) -> web.Response:
        return web.json_response({"labels": {key: t(key) for key in LABELS}, "version": VERSION})

    def _rate_limit(self, request: web.Request) -> None:
        clock = monotonic()
        self._attempts = {
            peer: times
            for peer, times in self._attempts.items()
            if times and times[-1] > clock - 60
        }
        if len(self._attempts) >= 128 and request.remote not in self._attempts:
            raise web.HTTPTooManyRequests()
        attempts = self._attempts.setdefault(request.remote or "", deque(maxlen=8))
        if len(attempts) == 8 and attempts[0] > clock - 60:
            raise web.HTTPTooManyRequests()
        attempts.append(clock)

    async def _pair(self, request: web.Request) -> web.Response:
        self._rate_limit(request)
        body = await request.json()
        if not isinstance(body, dict) or set(body) != {"code"}:
            raise web.HTTPBadRequest()
        code = body["code"]
        if not isinstance(code, str) or len(code) > 128:
            raise web.HTTPBadRequest()
        if not secrets.compare_digest(code.strip().encode(), self.code.encode()):
            raise web.HTTPUnauthorized()
        return self._session_response(request, {"ok": True})

    async def _device_pair(self, request: web.Request) -> web.Response:
        self._rate_limit(request)
        if not self._public_request(request):
            raise web.HTTPForbidden()
        body = await request.json()
        if (not isinstance(body, dict) or set(body) != {"code", "name"}
                or any(not isinstance(value, str) for value in body.values())):
            raise web.HTTPBadRequest()
        try:
            identity, token = self.devices.redeem(body["code"], body["name"], self.public_url)
        except PermissionError:
            raise web.HTTPUnauthorized() from None
        except ValueError:
            raise web.HTTPBadRequest() from None
        return web.json_response({"id": identity, "token": token,
                                  "relay_key": self.devices.relay_keys()[identity]})

    async def _device_session(self, request: web.Request) -> web.Response:
        self._rate_limit(request)
        if not self._public_request(request):
            raise web.HTTPForbidden()
        authorization = request.headers.get("Authorization", "")
        identity = self.devices.authenticate(authorization.removeprefix("Bearer "))
        if not authorization.startswith("Bearer ") or not identity:
            raise web.HTTPUnauthorized()
        return self._session_response(request, {"ok": True}, identity)

    def _session_response(
        self, request: web.Request, payload: dict[str, Any], identity: str = ""
    ) -> web.Response:
        clock = monotonic()
        self._sessions = {key: expiry for key, expiry in self._sessions.items() if expiry > clock}
        self._session_devices = {key: owner for key, owner in self._session_devices.items()
                                 if key in self._sessions}
        if identity:
            for key, owner in list(self._session_devices.items()):
                if owner == identity:
                    self._sessions.pop(key, None)
                    del self._session_devices[key]
        if len(self._sessions) >= 20:
            raise web.HTTPTooManyRequests()
        token = secrets.token_urlsafe(32)
        self._sessions[token] = clock + SESSION_SECONDS
        if identity:
            self._session_devices[token] = identity
        response = web.json_response(payload)
        response.set_cookie(
            COOKIE,
            token,
            httponly=True,
            samesite="Strict",
            secure=self._public_request(request),
            max_age=SESSION_SECONDS,
        )
        return response

    async def _logout(self, request: web.Request) -> web.Response:
        token = request.cookies.get(COOKIE, "")
        self._sessions.pop(token, None)
        self._session_devices.pop(token, None)
        response = web.json_response({"ok": True})
        response.del_cookie(COOKIE)
        return response

    async def _state(self, _request: web.Request) -> web.Response:
        return web.json_response(self.state.snapshot())

    async def _command(self, request: web.Request) -> web.Response:
        body = await request.json()
        if (not isinstance(body, dict) or not isinstance(body.get("command"), str)
                or body["command"] not in COMMANDS):
            raise web.HTTPBadRequest()
        argument = body.get("argument", "")
        if not isinstance(argument, str) or len(argument) > 100:
            raise web.HTTPBadRequest()
        self.client.control.send(Command(COMMANDS[body["command"]], argument))
        return web.json_response({"queued": True}, status=202)

    async def _preferences(self, request: web.Request) -> web.Response:
        body = await request.json()
        if not isinstance(body, dict) or set(body) != {
            "idle_enabled",
            "idle_channels",
            "farm_schedule",
        }:
            raise web.HTTPBadRequest()
        try:
            if type(body["idle_enabled"]) is not bool or not isinstance(
                body["idle_channels"], list
            ):
                raise ValueError("idle")
            if not all(isinstance(login, str) for login in body["idle_channels"]):
                raise ValueError("idle")
            channels = normalize_channels(body["idle_channels"])
            if body["idle_enabled"] and not channels:
                raise ValueError("idle")
            schedule = body["farm_schedule"]
            if not isinstance(schedule, dict) or set(schedule) != {
                "enabled",
                "days",
                "start",
                "end",
            }:
                raise ValueError("schedule")
            FarmSchedule.from_config(schedule)
        except (ValueError, TypeError, AttributeError):
            raise web.HTTPBadRequest() from None
        settings = self.client.settings
        settings.idle_enabled, settings.idle_channels = body["idle_enabled"], channels
        settings.farm_schedule = schedule
        settings.save()
        self.client.control.send(Command(CommandType.IDLE_CHANGED))
        self.client.control.send(Command(CommandType.SCHEDULE_CHANGED))
        return web.json_response({"queued": True}, status=202)
