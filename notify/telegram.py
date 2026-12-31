"""Telegram: сповіщення про події майнера і повне керування з телефона.

Нових залежностей не додає — Bot API це звичайні HTTPS-запити через уже наявний aiohttp.

Безпека: команди приймаються **лише** від chat_id зі списку в налаштуваннях. Бот із
повним керуванням, доступний будь-кому, хто його знайде, — це чужий доступ до твого
акаунта Twitch, тому перевірка жорстка й без винятків.
"""
from __future__ import annotations

import asyncio
import html
import logging
from collections.abc import Callable
from pathlib import Path
from time import time
from typing import TYPE_CHECKING, Any

import aiohttp

from core.config import REPORT_DAYS
from core.config import TRACE as CALL
from core.events import (
    AccountLinkLost,
    AccountLinkNeeded,
    CampaignAppeared,
    CampaignFinished,
    Command,
    CommandType,
    ConnectionLost,
    ConnectionRestored,
    DeadlineRisk,
    DropClaimed,
    Event,
    LoginRequired,
    MinerError,
    MinerStarted,
    MinerStopped,
    ProgressStalled,
    ProtocolStale,
    Router,
    StatusChanged,
    StreamOffline,
    TwinPaused,
    TwinResumed,
    TwinSuspected,
    UpdateAvailable,
    UpdateFailed,
    WatchingChanged,
    WatchUncounted,
)
from core.i18n import t
from core.protocol import TELEGRAM_ENDPOINT as TELEGRAM_API
from core.twin import TwinGuard
from notify.remote_discovery import RemoteDiscovery
from notify.telegram_client import TelegramClient
from notify.telegram_commands import parse_command
from notify.telegram_views import (
    button_commands,
    command_catalog,
    control_buttons,
    control_keyboard,
    format_deadline_risk,
    format_link_hint,
    format_new_campaigns,
    help_text,
    render_campaigns,
    render_export_error,
    render_export_success,
    render_inventory,
    render_priority,
    render_report,
    render_status,
    render_watch,
    update_buttons,
)

__all__ = [
    "BIO",
    "SAY",
    "TelegramNotifier",
    "button_commands",
    "check_token",
    "command_catalog",
    "control_buttons",
    "control_keyboard",
    "find_chats",
    "help_text",
    "send_greeting",
    "update_buttons",
]

if TYPE_CHECKING:
    from core.client import MinerClient as Twitch

# Мова опису бота, під якою копії програми лишають одна одній записку.
# Інтерлінгва: інтерфейсу Telegram нею немає, тож у профілі бота цього
# тексту не побачить ніхто. Див. `core/twin.py`.
TWIN_SLOT = "ia"

logger = logging.getLogger("TwitchDrops")



# ================================================================ майстер налаштування
#
# Окремо від `TelegramNotifier`: майстер працює з токеном, якого в налаштуваннях
# ще немає, і має відповісти «цей токен живий?» до того, як щось збережеться.
# Нотифаєр же піднімає довгу сесію й читає токен із конфігу — для перевірки
# чужого рядка він не годиться.

async def _probe(token: str, method: str, **payload: Any) -> tuple[Any, str]:
    """Один короткий виклик Bot API. Повертає (результат, помилка-для-людини)."""
    if not token.strip():
        return None, t("tg_token_empty")
    url = TELEGRAM_API.format(token=token.strip(), method=method)
    try:
        timeout = aiohttp.ClientTimeout(total=15)
        async with (
            aiohttp.ClientSession(timeout=timeout) as session,
            session.post(url, json=payload) as response,
        ):
            data = await response.json()
    except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
        return None, t("tg_token_offline", error=type(exc).__name__)
    except ValueError:
        return None, t("tg_token_garbage")
    if not data.get("ok"):
        # 401 при кривому токені — найчастіша помилка, і опис у неї невиразний
        description = data.get("description", "")
        if "unauthorized" in description.lower():
            return None, t("tg_token_unknown")
        return None, t("tg_token_denied",
                       reason=description or t("tg_token_silent"))
    return data.get("result"), ""


async def check_token(token: str) -> tuple[str, str]:
    """Чи живий токен. Повертає (@ім'я бота, помилка)."""
    result, error = await _probe(token, "getMe")
    if error:
        return "", error
    return (result or {}).get("username", ""), ""


async def find_chats(token: str) -> tuple[list[tuple[int, str]], str]:
    """Хто вже писав боту: [(chat_id, підпис)]. Порожньо — ще ніхто."""
    result, error = await _probe(token, "getUpdates", timeout=0)
    if error:
        return [], error
    found: list[tuple[int, str]] = []
    seen: set[int] = set()
    for update in result or []:
        message = update.get("message") or update.get("edited_message")
        if not message:
            continue
        chat = message["chat"]
        chat_id = chat["id"]
        if chat_id in seen:
            continue
        seen.add(chat_id)
        name = chat.get("username") or " ".join(
            bit for bit in (chat.get("first_name"), chat.get("last_name")) if bit
        ) or chat.get("title") or str(chat_id)
        found.append((chat_id, name))
    return found, ""


async def send_greeting(token: str, chat_id: int) -> str:
    """Вітальне повідомлення в чат. Повертає помилку або порожній рядок."""
    _, error = await _probe(
        token, "sendMessage", chat_id=chat_id,
        text=t("tg_connected"),
        reply_markup=control_keyboard(),
    )
    return error


async def known_chats(token: str, chat_ids: list[int]) -> tuple[list[tuple[int, str]], str]:
    """Перевіряє збережені чати, не перериваючи getUpdates робочого бота."""
    found = []
    for chat_id in dict.fromkeys(chat_ids):
        chat, error = await _probe(token, "getChat", chat_id=chat_id)
        if error:
            return [], error
        if not isinstance(chat, dict) or chat.get("id") != chat_id:
            return [], t("tg_token_garbage")
        name = chat.get("username") or chat.get("title") or chat.get("first_name") or str(chat_id)
        found.append((chat_id, name))
    return found, ""




def _file_bytes(path: Path) -> bytes:
    """Читання файлу винесено з async, щоб не блокувати цикл і не дратувати лінтер."""
    try:
        return path.read_bytes()
    except OSError:
        return b""


# Маршрути «подія → текст у Telegram». Оголошено до класу, бо декоратори в
# тілі класу виконуються під час його створення.
SAY = Router()
# Той самий прийом для короткого рядка в профілі бота.
BIO = Router()


class TelegramNotifier:
    def __init__(self, twitch: Twitch, *,
                 panel_link: Callable[[], tuple[str, str]] | None = None,
                 device_invite: Callable[[], str] | None = None):
        self._twitch = twitch
        self._panel_link = panel_link
        self._device_invite = device_invite
        self._settings = twitch.settings
        self._client = TelegramClient(
            token=self._config.get("bot_token", ""),
            allowed_chat_ids=lambda: self._chat_ids,
            on_command=self._handle_command,
            default_keyboard=control_keyboard,
            commands_provider=command_catalog,
            on_conflict=lambda: self._twin.conflict(),
        )
        self._twin = TwinGuard(
            twitch, read=self._read_twin, write=self._write_twin,
            on_role=self._twin_role,
        )
        self._twin_task: asyncio.Task[None] | None = None
        self._report_task: asyncio.Task[None] | None = None
        self._discovery_task: asyncio.Task[None] | None = None
        self._discovery = (
            RemoteDiscovery(lambda *a, **kw: self._api(*a, **kw), panel_link)
            if panel_link else None
        )
        self._unsubscribe: Any = None
        # троттлінг рутини: не частіше ніж раз на стільки секунд для того самого типу
        self._last_routine: dict[str, float] = {}

    # ------------------------------------------------------------ життєвий цикл

    @property
    def client(self) -> TelegramClient:
        return self._client

    @property
    def _config(self) -> dict[str, Any]:
        return self._settings.telegram

    @property
    def _chat_ids(self) -> list[int]:
        return list(self._config["chat_ids"])

    @property
    def _session(self) -> aiohttp.ClientSession | None:
        return self._client.session

    @_session.setter
    def _session(self, value: aiohttp.ClientSession | None) -> None:
        self._client.session = value

    @property
    def _offset(self) -> int:
        return self._client.offset

    @_offset.setter
    def _offset(self, value: int) -> None:
        self._client.offset = value

    @property
    def _poll_task(self) -> asyncio.Task[None] | None:
        return self._client.poll_task

    @_poll_task.setter
    def _poll_task(self, value: asyncio.Task[None] | None) -> None:
        self._client.poll_task = value

    @property
    def _bio(self) -> str:
        return self._client.bio

    @_bio.setter
    def _bio(self, value: str) -> None:
        self._client._bio = value

    async def start(self) -> None:
        token = self._config.get("bot_token", "")
        if not token:
            logger.warning("Telegram увімкнено, але bot_token порожній")
            return
        self._client.token = token
        await self._client.start()
        if self._discovery is not None:
            self._discovery_task = asyncio.create_task(self._discovery_loop())
        self._unsubscribe = self._twitch.events.subscribe(self._on_event)
        self._twin_task = asyncio.create_task(self._twin.run())
        if self._config["allow_control"]:
            await self.register_commands()
            if self._chat_ids:
                self._start_poll_task()
            else:
                # без білого списку раніше брали першого, хто написав боту —
                # то був чужий доступ до акаунта Twitch. Власника ставить лише майстер.
                logger.warning(
                    "Керування з Telegram вимкнено: не задано жодного chat_id. "
                    "Підключи бота в Налаштуваннях — майстер сам запише chat_id."
                )
        if self._config["report_every_hours"] > 0:
            self._report_task = asyncio.create_task(self._report_loop())
        logger.info("Telegram-сповіщення активні")
        await self._ensure_profile_photo()
        await self._set_description()
        await self._set_bio(t("farm_idle"))

    async def stop(self) -> None:
        if self._twin_task is not None:
            self._twin_task.cancel()
            await asyncio.gather(self._twin_task, return_exceptions=True)
            self._twin_task = None
            try:
                await asyncio.wait_for(self._twin.release(), timeout=10)
            except asyncio.TimeoutError:
                logger.warning("Позначку активної копії не знято; вона спливе сама")
        if self._discovery_task is not None:
            self._discovery_task.cancel()
            try:
                await self._discovery_task
            except asyncio.CancelledError:
                pass
            self._discovery_task = None
            if self._discovery is not None:
                try:
                    await asyncio.wait_for(self._discovery.publish([], enabled=False), timeout=10)
                except (asyncio.TimeoutError, aiohttp.ClientError):
                    logger.warning("APK: не вдалося відкликати запис; він спливе за 120 секунд")
        if self._unsubscribe is not None:
            self._unsubscribe()
            self._unsubscribe = None
        if self._report_task is not None:
            self._report_task.cancel()
            try:
                await self._report_task
            except (asyncio.CancelledError, Exception):
                pass
            self._report_task = None
        await self._client.stop()

    # ------------------------------------------------------------ транспорт

    # ------------------------------------------------------------ друга копія

    async def _read_twin(self) -> str | None:
        answer = await self._api("getMyDescription", language_code=TWIN_SLOT)
        return str(answer.get("description") or "") if isinstance(answer, dict) else None

    async def _write_twin(self, text: str) -> bool:
        return bool(await self._api(
            "setMyDescription", description=text, language_code=TWIN_SLOT))

    def _twin_role(self, active: bool) -> None:
        """Команди бота слухає лише активна копія.

        Дві копії, що слухають разом, розбирають повідомлення навперебій:
        «Пауза» могла б дійти саме до тієї, яка й так стоїть.
        """
        if not active:
            self._client.stop_polling()
        elif self._config["allow_control"] and self._chat_ids:
            self._start_poll_task()

    async def _discovery_loop(self) -> None:
        assert self._discovery is not None
        while True:
            try:
                # Запис у чаті один на всіх: копія на паузі затирала б адресу активної.
                if not self._twitch.yielded_to:
                    await self._discovery.publish(
                        self._chat_ids, enabled=self._config["allow_control"])
            except Exception as exc:
                # Не друкувати URL Bot API: він містить token.
                logger.warning("APK: помилка оновлення службового запису (%s)", type(exc).__name__)
            await asyncio.sleep(45)

    @property
    def _api(self) -> Any:
        return self._client._api

    @_api.setter
    def _api(self, value: Any) -> None:
        self._client._api = value

    async def send(
        self, text: str, *, chat_id: int | None = None, keyboard: bool = False,
        markup: dict | None = None,
    ) -> None:
        await self._client.send(text, chat_id=chat_id, keyboard=keyboard, markup=markup)

    async def register_commands(self) -> bool:
        return await self._client.register_commands()

    async def discover_chat_ids(self) -> list[int]:
        return await self._client.discover_chat_ids()

    async def send_test(self) -> None:
        await self._client.send_test(self._chat_ids)

    # ------------------------------------------------------------ події → повідомлення

    def _on_event(self, event: Event) -> Any:
        # Копія на паузі мовчить: бот у них спільний, і її «призупинено» чи
        # звіт читались би як новини від тієї, що фармить.
        if self._twitch.yielded_to and not isinstance(event, TwinPaused):
            return None
        bio = self._bio_text(event)
        text = self._format(event)
        if bio is None and text is None:
            return None

        async def deliver() -> None:
            if bio is not None:
                await self._set_bio(bio)
            if text is None:
                return
            logger.log(CALL, f"Telegram: надсилаю {type(event).__name__}")
            if isinstance(event, UpdateAvailable) and event.files:
                await self.send(text, markup=update_buttons())
                return
            await self.send(text, keyboard=isinstance(event, MinerStarted))

        return deliver()

    def _bio_text(self, event: Event) -> str | None:
        """Рядок у профіль бота (short description, до 120 символів).

        ⚠️ Тільки стан, без назви каналу. Профіль бота бачать усі, кому він
        трапиться, і кого саме дивиться майнер — не їхня справа. Друга причина
        практична: з каналом у рядку біо перемальовувалось на кожному
        перемиканні й дарма молотило Bot API, хоча стан лишався тим самим.
        """
        return BIO.dispatch(event, owner=self)

    # ⚠️ Ці маршрути свідомо НЕ входять у перевірку повноти показу подій. Біо —
    # допоміжний канал: його бачить лише той, хто відкриє профіль бота. Подія,
    # яка більше ніде не показується, лишається загубленою, навіть якщо вона є
    # тут, — тож зараховувати біо за «показали» означало б послабити перевірку
    # рівно там, де вона потрібна.

    @BIO.on(WatchingChanged)
    def _bio_watching(self, event: WatchingChanged) -> str:
        return t("farm_idle") if event.channel is None else t("farm_going")

    @BIO.on(ProgressStalled)
    def _bio_stalled(self, event: ProgressStalled) -> str:
        return t("tg_bio_stalled", minutes=event.minutes_without_progress)

    @BIO.on(WatchUncounted)
    def _bio_uncounted(self, event: WatchUncounted) -> str:
        return t("farm_uncounted")

    @BIO.on(StatusChanged)
    def _bio_status(self, event: StatusChanged) -> str | None:
        if event.text == t("status_paused"):
            return t("farm_paused")
        if event.text.startswith(t("status_stalled", minutes="").rstrip()):
            return t("farm_stalled")
        if event.text == t("status_uncounted"):
            return t("farm_uncounted")
        return None

    @BIO.on(ConnectionLost)
    def _bio_offline(self, event: ConnectionLost) -> str:
        return t("tg_bio_offline")

    @BIO.on(MinerStopped)
    def _bio_stopped(self, event: MinerStopped) -> str:
        return t("tg_bio_stopped")

    @BIO.on(MinerStarted)
    def _bio_started(self, event: MinerStarted) -> str:
        return t("farm_idle")

    async def _set_bio(self, text: str) -> None:
        await self._client.set_bio(text)

    async def _set_description(self) -> None:
        await self._client.set_description()

    def _routine_allowed(self, key: str, min_interval: float = 60.0) -> bool:
        now = time()
        if now - self._last_routine.get(key, 0.0) < min_interval:
            return False
        self._last_routine[key] = now
        return True

    def _format(self, event: Event) -> str | None:
        """Текст повідомлення для події — або `None`, якщо показувати нічого.

        Маршрути нижче. Раніше тут стояла драбина з двадцяти шести
        `isinstance`, згрупована трьома `if cfg[...]`, і кожен новий тип події
        доводилось вписувати в потрібне місце драбини — а таких драбин у
        програмі було три, у вікні, журналі й тут.
        """
        return SAY.dispatch(event, owner=self, allow=self._group_wanted)

    def _group_wanted(self, group: str) -> bool:
        """Чи показує людина цю групу сповіщень."""
        return bool(self._config[f"notify_{group}"])

    # ------------------------------------------------------- важливе

    @SAY.on(MinerStarted, group="critical")
    def _say_started(self, event: MinerStarted) -> str:
        where = t("tg_in_tray") if event.tray else t("tg_in_window")
        return t("tg_started", where=where, version=html.escape(event.version))

    @SAY.on(LoginRequired, group="critical")
    def _say_login(self, event: LoginRequired) -> str:
        return t("tg_login", code=html.escape(event.user_code),
                 uri=html.escape(str(event.verification_uri)))

    @SAY.on(ProgressStalled, group="critical")
    def _say_stalled(self, event: ProgressStalled) -> str:
        why = (
            t("tg_stalled_else", name=html.escape(event.counted_elsewhere))
            if event.counted_elsewhere
            else t("tg_stalled_manual")
        )
        return t("tg_stalled", minutes=event.minutes_without_progress,
                 channel=html.escape(event.channel_name), why=why)

    @SAY.on(WatchUncounted, group="critical")
    def _say_uncounted(self, event: WatchUncounted) -> str:
        return t("tg_uncounted", channel=html.escape(event.channel_name))

    @SAY.on(UpdateAvailable, group="critical")
    def _say_update(self, event: UpdateAvailable) -> str | None:
        # files == 0 означає «та сама версія, качати нічого» — про це в бот не
        # пишемо, інакше кожна перевірка оновлень була б повідомленням
        if not event.files:
            return None
        return t("tg_update", version=html.escape(event.version),
                 files=event.files, kb=event.bytes_to_fetch // 1024)

    @SAY.on(AccountLinkLost, group="critical")
    def _say_link_lost(self, event: AccountLinkLost) -> str:
        return t("tg_link_lost",
                 names=html.escape(", ".join(event.campaigns)),
                 minutes=event.minutes_lost)

    @SAY.on(AccountLinkNeeded, group="critical")
    def _say_link_hint(self, event: AccountLinkNeeded) -> str:
        return format_link_hint(event.campaigns)

    @SAY.on(TwinPaused, group="critical")
    def _say_twin_paused(self, event: TwinPaused) -> str:
        key = "twin_waiting" if event.main else "twin_paused"
        return "⏸ " + html.escape(t(key, host=event.host, me=self._twin.host))

    @SAY.on(TwinResumed, group="critical")
    def _say_twin_resumed(self, event: TwinResumed) -> str:
        return "▶️ " + html.escape(t("twin_resumed", host=event.host, me=self._twin.host))

    @SAY.on(TwinSuspected, group="critical")
    def _say_twin_suspected(self, event: TwinSuspected) -> str:
        return "⚠️ " + html.escape(t("twin_suspected"))

    @SAY.on(UpdateFailed, group="critical")
    def _say_update_fail(self, event: UpdateFailed) -> str:
        return t("tg_update_fail", reason=html.escape(event.reason))

    @SAY.on(ProtocolStale, group="critical")
    def _say_protocol(self, event: ProtocolStale) -> str:
        if event.storm:
            return t("tg_protocol_storm")
        names = ", ".join(html.escape(name) for name in event.operations)
        return t("tg_protocol_stale", names=names)

    @SAY.on(CampaignAppeared, group="critical")
    def _say_new_campaigns(self, event: CampaignAppeared) -> str:
        return format_new_campaigns(event.campaigns)

    @SAY.on(DeadlineRisk, group="critical")
    def _say_deadline(self, event: DeadlineRisk) -> str:
        return format_deadline_risk(event.campaigns)

    @SAY.on(ConnectionLost, group="critical")
    def _say_conn_lost(self, event: ConnectionLost) -> str:
        return t("tg_conn_lost", reason=html.escape(event.reason))

    @SAY.on(ConnectionRestored, group="critical")
    def _say_conn_ok(self, event: ConnectionRestored) -> str:
        return t("tg_conn_ok", seconds=round(event.downtime_seconds))

    @SAY.on(MinerError, group="critical")
    def _say_error(self, event: MinerError) -> str:
        return t("tg_error", message=html.escape(event.message))

    @SAY.on(MinerStopped, group="critical")
    def _say_stopped(self, event: MinerStopped) -> str:
        return t("tg_stopped", reason=html.escape(event.reason))

    # ------------------------------------------------------- нагороди

    @SAY.on(DropClaimed, group="rewards")
    def _say_claimed(self, event: DropClaimed) -> str:
        return t("tg_claimed", rewards=html.escape(event.rewards),
                 game=html.escape(event.game))

    @SAY.on(CampaignFinished, group="rewards")
    def _say_campaign_done(self, event: CampaignFinished) -> str:
        return t("tg_campaign_done", name=html.escape(event.campaign_name),
                 game=html.escape(event.game))

    # ------------------------------------------------------- рутина

    @SAY.on(WatchingChanged, group="routine")
    def _say_switched(self, event: WatchingChanged) -> str | None:
        if event.channel is None or not self._routine_allowed("watching"):
            return None
        game = html.escape(event.channel.game or "—")
        return t("tg_switched", channel=html.escape(event.channel.name),
                 game=game)

    @SAY.on(StreamOffline, group="routine")
    def _say_offline(self, event: StreamOffline) -> str | None:
        if not self._routine_allowed("offline"):
            return None
        return t("tg_offline", channel=html.escape(event.channel_name))

    # ------------------------------------------------------------ періодичний звіт

    async def _report_loop(self) -> None:
        interval = max(1, int(self._config["report_every_hours"])) * 3600
        while True:
            await asyncio.sleep(interval)
            if self._twitch.yielded_to:
                continue
            try:
                await self.send(self._status_text())
            except Exception:
                logger.exception("Не вдалося надіслати періодичний звіт")

    # ------------------------------------------------------------ тексти станів

    def _status_text(self) -> str:
        return render_status(self._twitch)

    def _inventory_text(self) -> str:
        return render_inventory(self._twitch.campaigns)

    def _campaigns_text(self) -> str:
        return render_campaigns(self._twitch.campaigns)

    # ------------------------------------------------------------ команди

    def _start_poll_task(self) -> None:
        """Запускає цикл команд під наглядом.

        Наглядач тут не про красу. Одного разу таска опитування померла тихо: команди
        оброблялись, потім перестали, і в логу — жодного рядка. Мовчазна смерть циклу
        керування виглядає для користувача точно як «бот зламався», тому тепер вона
        і помітна, і самовиправна.
        """
        self._client.start_polling()

    def _poll_task_died(self, task: asyncio.Task[None]) -> None:
        self._client._poll_task_died(task)

    def _restart_poll(self) -> None:
        self._client._restart_poll()

    async def _poll_loop(self) -> None:
        await self._client._poll_loop()

    async def _process_update(self, update: dict[str, Any]) -> None:
        await self._client._process_update(update)

    async def _process_callback(self, callback: dict[str, Any]) -> None:
        await self._client._process_callback(callback)

    async def _handle_command(self, chat_id: int, text: str) -> None:
        parsed = parse_command(text, button_commands())
        if parsed is None:
            return
        command, argument = parsed.name, parsed.argument
        if command == "start" and argument == "tunnel":
            command = "tunnel"
        control = self._twitch.control

        if command in ("start", "help", "menu"):
            await self.send(help_text(), chat_id=chat_id, keyboard=True)
        elif command == "status":
            await self.send(self._status_text(), chat_id=chat_id, keyboard=True)
        elif command == "inventory":
            await self.send(self._inventory_text(), chat_id=chat_id, keyboard=True)
        elif command == "campaigns":
            await self.send(self._campaigns_text(), chat_id=chat_id, keyboard=True)
        elif command == "pair":
            if (chat_id <= 0 or chat_id not in self._chat_ids
                    or not self._config["allow_control"]):
                return
            try:
                if self._device_invite is None:
                    raise ValueError("Panel unavailable")
                code = self._device_invite()
                body = t("tg_pair_code", code=html.escape(code))
            except Exception as exc:
                logger.warning("Telegram /pair: %s", type(exc).__name__)
                body = t("tg_pair_unavailable")
            await self.send(body, chat_id=chat_id, keyboard=True)
        elif command in ("tunnel", "panel"):
            # Код керування — тільки власникам із чинного білого списку.
            if chat_id not in self._chat_ids or not self._config["allow_control"]:
                return
            url, code = self._panel_link() if self._panel_link is not None else ("", "")
            body = (t("tg_tunnel_link", url=html.escape(url), code=html.escape(code))
                    if url and code else t("tg_tunnel_unavailable"))
            await self.send(body, chat_id=chat_id, keyboard=True)
        elif command == "pause":
            control.send(Command(CommandType.PAUSE))
            await self.send(t("tg_paused"), chat_id=chat_id, keyboard=True)
        elif command == "resume":
            control.send(Command(CommandType.RESUME))
            await self.send(t("tg_resumed"), chat_id=chat_id, keyboard=True)
        elif command == "reload":
            control.send(Command(CommandType.RELOAD))
            await self.send(t("tg_reloading"), chat_id=chat_id, keyboard=True)
        elif command == "reboot":
            # відповідаємо ДО перезапуску: після нього ця сесія бота вже мертва
            await self.send(t("tg_rebooting"), chat_id=chat_id)
            control.send(Command(CommandType.REBOOT))
        elif command == "report":
            days = REPORT_DAYS
            if argument.strip().isdigit():
                days = max(1, min(365, int(argument.strip())))
            body = self._twitch.history.summary(days)
            await self.send(render_report(body), chat_id=chat_id, keyboard=True)
        elif command == "export":
            await self._handle_export(chat_id)
        elif command == "update":
            control.send(Command(CommandType.APPLY_UPDATE))
            await self.send(t("tg_updating"), chat_id=chat_id, keyboard=True)
        elif command == "later":
            # Відкладаємо до наступного запуску: перевірка робиться раз на
            # старті, тож окремий таймер тут був би зайвою механікою.
            self._twitch.update_postponed = True
            await self.send(t("tg_later"), chat_id=chat_id, keyboard=True)
        elif command == "hide":
            control.send(Command(CommandType.HIDE_WINDOW))
            await self.send(t("tg_hidden"), chat_id=chat_id, keyboard=True)
        elif command == "show":
            control.send(Command(CommandType.SHOW_WINDOW))
            await self.send(t("tg_shown"), chat_id=chat_id, keyboard=True)
        elif command == "switch":
            if not argument:
                await self.send(t("tg_switch_need"), chat_id=chat_id)
                return
            control.send(Command(CommandType.SWITCH, argument))
            await self.send(t("tg_switching", channel=html.escape(argument)),
                            chat_id=chat_id)
        elif command == "priority":
            await self._handle_priority(chat_id, argument)
        elif command == "watch":
            await self._handle_watch(chat_id, argument)
        else:
            await self.send(t("tg_unknown"), chat_id=chat_id, keyboard=True)

    def _export_dir(self) -> Path:
        from core.config import STATE_DIR
        return STATE_DIR

    async def _handle_export(self, chat_id: int) -> None:
        from core import export

        try:
            paths = export.write_all(
                self._export_dir(),
                entries=self._twitch.history.entries(),
                campaigns=self._twitch.campaigns,
            )
        except OSError as error:
            await self.send(
                render_export_error(str(error)),
                chat_id=chat_id, keyboard=True,
            )
            return
        await self.send(
            render_export_success(paths),
            chat_id=chat_id, keyboard=True,
        )
        for path in paths:
            if path.suffix.lower() != ".csv":
                continue
            payload = _file_bytes(path)
            if payload:
                await self._send_document(
                    payload, filename=path.name, chat_id=chat_id,
                )

    async def _send_document(self, data: bytes, *, filename: str, chat_id: int) -> None:
        """Кладе файл у чат. Немає сесії (тести) — мовчки пропускаємо."""
        await self._client.send_document(data, filename=filename, chat_id=chat_id)

    async def _ensure_profile_photo(self) -> None:
        """Ставить аватар бота з іконки програми, один раз на версію."""
        from core.config import VERSION
        from gui.icon import profile_photo_jpeg

        if self._config.get("photo_version") == VERSION:
            return
        if await self._set_profile_photo(profile_photo_jpeg()):
            self._config["photo_version"] = VERSION
            self._settings.touch()
            self._settings.save()
            logger.info("Аватар Telegram-бота оновлено")

    async def _set_profile_photo(self, jpeg: bytes) -> bool:
        return await self._client.set_profile_photo(jpeg)


    async def _handle_priority(self, chat_id: int, argument: str) -> None:
        bits = argument.split(maxsplit=1)
        if len(bits) < 2 or bits[0].lower() not in ("add", "remove"):
            current = self._settings.priority
            await self.send(render_priority(current), chat_id=chat_id)
            return
        action, game = bits[0].lower(), bits[1].strip()
        kind = CommandType.PRIORITY_ADD if action == "add" else CommandType.PRIORITY_REMOVE
        self._twitch.control.send(Command(kind, game))
        key = "tg_priority_added" if action == "add" else "tg_priority_removed"
        await self.send(t(key, game=html.escape(game)), chat_id=chat_id)

    async def _handle_watch(self, chat_id: int, argument: str) -> None:
        """Список спостереження — про нові кампанії яких ігор повідомляти.

        Окремо від пріоритету навмисно: пріоритет міняє, що фармити зараз, а це
        лише новини. Людина може хотіти знати про нову кампанію Rocket League,
        не перериваючи фарм WoT.
        """
        bits = argument.split(maxsplit=1)
        if len(bits) < 2 or bits[0].lower() not in ("add", "remove"):
            current = self._settings.watch_games
            await self.send(render_watch(current), chat_id=chat_id, keyboard=True)
            return
        action, game = bits[0].lower(), bits[1].strip()
        current = list(self._settings.watch_games)
        lowered = [item.lower() for item in current]
        if action == "add":
            if game.lower() in lowered:
                await self.send(t("tg_watch_already", game=html.escape(game)),
                                chat_id=chat_id, keyboard=True)
                return
            current.append(game)
        else:
            current = [item for item in current if item.lower() != game.lower()]
        self._settings.watch_games = current
        self._settings.touch()
        self._settings.save()
        key = "tg_watch_added" if action == "add" else "tg_watch_removed"
        await self.send(t(key, game=html.escape(game)),
                        chat_id=chat_id, keyboard=True)
