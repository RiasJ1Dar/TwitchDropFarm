"""Майнер: що дивитись, коли перемикатись і як зарахувати хвилину.

Тут лишилась тільки логіка рішень. Мережа живе в `api`, авторизація в `identity`,
підписки в `pubsub`, модель у `model` — майнер їх складає докупи й нічого не знає
ні про заголовки, ні про інтерфейс.
"""
from __future__ import annotations

import asyncio
import logging
from collections import OrderedDict, deque
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from time import monotonic
from typing import Any

from core import protocol, pubsub
from core.api import Aborted, ApiError, TwitchApi
from core.campaigns import (
    CampaignTracker,
    campaign_snapshot,
    check_deadlines,
    check_link_hints,
    check_links,
    check_losses,
    check_watchlist,
    needs_rescue,
    weekly_report,
)
from core.channel_selection import ChannelSelector, should_switch
from core.channel_selection import can_farm as channel_can_farm
from core.channels import Channel
from core.config import (
    ALMOST_THERE_MINUTES,
    CHANNEL_REFRESH_DELAY,
    HISTORY_FILE,
    IMAGE_DIR,
    PROTOCOL_PROBE_EVERY,
    PROTOCOL_PROBE_PAUSE,
    RESTART_PAUSE,
    SEEN_CAMPAIGNS_FILE,
    STATE_DIR,
    TRACE,
    FarmMode,
    Stage,
)
from core.events import (
    CampaignFinished,
    CampaignSnapshot,
    ChannelSnapshot,
    ChannelsUpdated,
    Command,
    CommandType,
    ConnectionLost,
    ConnectionRestored,
    ControlBus,
    DropClaimed,
    DropProgress,
    EventBus,
    InventoryUpdated,
    LoggedIn,
    LoginRequired,
    MinerError,
    MinerStopped,
    ProtocolStale,
    StreamOffline,
    TwinPaused,
    TwinResumed,
    TwinSuspected,
    WatchingChanged,
    WindowVisibility,
)
from core.history import History
from core.i18n import t
from core.identity import Identity
from core.idle import IDLE_REFRESH_SECONDS, IdleChannels
from core.images import ImageCache
from core.inventory import InventoryLoader
from core.model import Campaign, Drop
from core.schedule import FarmSchedule
from core.seen import SeenCampaigns
from core.selection import (
    SELECTION_LOOKAHEAD,
    CampaignCandidate,
    SelectionPolicy,
    SkipReason,
    select_games,
)
from core.settings import Settings
from core.toolbox import (
    Game,
    Slot,
    TaskKeeper,
    describe_exception,
    guard_task,
    race,
    sleep_unless,
)
from core.twin import ElsewhereWatch
from core.update_manager import UpdateCoordinator
from core.watch_session import WatchHooks, WatchSession
from core.watchdog import (
    StallDetector,
    build_probe_variables,
    note_delivery_failed,
    note_delivery_ok,
)
from core.watchdog import (
    probe_protocol as probe_queries,
)

log = logging.getLogger("TwitchDrops")

# Як часто звіряти хвилини з інвентарем, коли Twitch звітує чужий дроп.
COUNTED_SYNC_EVERY = 120.0


class Restart(Exception):
    """Прохання підняти ядро наново, не закриваючи вікно."""


class Quit(Exception):
    """Прохання завершити роботу."""


class Miner:
    """Ядро застосунку."""

    def __init__(self, settings: Settings, events: EventBus | None = None):
        self.settings = settings
        self.events = events or EventBus()
        self.control = ControlBus()
        # показати/сховати вікно — повз чергу, інакше чекало б кінця стадії
        self.control.set_immediate_handler(self._apply)

        self.api = TwitchApi(
            client=protocol.ANDROID,
            proxy=settings.proxy,
            on_network_lost=self._network_lost,
            on_network_back=self._network_back,
            should_stop=lambda: self._quitting.is_set(),
        )
        self.identity = Identity(self.api, obtain_token=self._sign_in)
        self.api._auth_headers = self.identity.graphql_headers

        self.topics = pubsub.SocketPool(
            events=self.events,
            session_factory=self.api.session,
            token_source=self.identity.access_token,
            login_gate=self.identity.wait_ready,
            proxy=settings.proxy or None,
        )

        # стан
        self._stage = Stage.IDLE
        # інвентар замовлено, але ще не перечитано — див. `go`
        self._reload_due = False
        self._stage_changed = asyncio.Event()
        self._quitting = asyncio.Event()
        self._paused = False
        # ім'я комп'ютера, копії на якому ми поступились фармом
        self.yielded_to = ""
        self.elsewhere = ElsewhereWatch()
        self._schedule_blocked = False
        self._schedule_error = ""
        self.reboot_requested = False

        self.campaigns: list[Campaign] = []
        self._by_id: dict[str, Campaign] = {}
        self._drops: dict[str, Drop] = {}
        self.wanted = []  # сеттер нижче будує ще й індекс пріоритетів
        self.channel_selector = ChannelSelector(self)
        self.idle_channels = IdleChannels(self)
        # точкові топіки активного каналу; тримаємо імена, щоб відписати
        self._live_topics: list[str] = []
        # рейд, до якого вже приєднались: Twitch шле подію кілька разів
        self._joined_raid: str = ""

        self._tasks = TaskKeeper()
        self._upkeep_task: asyncio.Task[None] | None = None
        self._refresh_task: asyncio.Task[None] | None = None
        self.watch_session = WatchSession(WatchHooks(
            allowed=lambda: self.watch_allowed,
            progress_mark=lambda: self._progress_mark(),
            confirm=lambda channel, valid: self._confirm_progress(channel, valid=valid),
            completed=lambda channel: self._refresh_completed_drops(channel),
            delivered=lambda channel: self._note_delivery_ok(channel),
            failed=lambda channel: self._note_delivery_failed(channel),
            check_stall=lambda before, channel: self._check_stall(before, channel),
            stop=lambda: self.stop_watching(),
            idle=lambda: self.watch_session.idle,
        ), self._tasks)
        self._upcoming: deque[datetime] = deque()

        self._full_sweep = False
        self.stall_detector = StallDetector()
        self._stall_since: float | None = None
        self._stall_alerted = False
        # назва кампанії, якій Twitch зараховує наш перегляд замість нашої
        self._counted_elsewhere = ""
        self._delivery_failures = 0
        self._counted_synced = -COUNTED_SYNC_EVERY
        self._shown_progress: dict[str, tuple[int, int]] = {}
        # людина натиснула «Відкласти» — до наступного запуску не нагадуємо
        self.update_postponed = False
        # Стан оновлення тримає координатор, а не майнер. `_update_plan`,
        # `_updating` і `_update_problem` нижче — властивості до нього.
        self.updater = UpdateCoordinator(self)
        # коли востаннє питали Twitch, чи живі наші persisted-запити
        self._protocol_checked = 0.0
        self.inventory = InventoryLoader(
            lambda payload: self.graphql(payload), lambda: str(self.identity.user_id),
            self.events.status,
        )

        # Ядро історію лише читає. Підписку на запис робить `main`, і не з
        # педантизму: `Miner` створюють і тести, а вони не сміють дописувати
        # вигадані нагороди у справжній файл користувача. Одного разу вже
        # дописали.
        self.history = History(HISTORY_FILE)
        self.images = ImageCache(IMAGE_DIR, self.api)
        # Які кампанії вже бачили — щоб «нова» означало справді нову, а перший
        # запуск не сипав повідомленнями про все, що існувало й до нас.
        self.seen = SeenCampaigns(SEEN_CAMPAIGNS_FILE)
        # Відстеження стану кампаній, дедлайнів, зв'язків та втрат
        self.tracker = CampaignTracker(
            risk_reported=self.history.campaigns_warned(),
            loss_told=self.history.losses_told(), link_state_dir=STATE_DIR,
            account_id=lambda: self.identity.user_id,
        )
        self._risk_reported: set[str] = self.tracker.risk_reported
        self._link_told: set[str] = self.tracker.link_told
        self._loss_told: set[str] = self.tracker.loss_told
        # видачі й завершені кампанії, про які вже сказали: (акаунт, id)
        self._rewards_told: set[tuple[int, str]] = self.history.rewards_told()
        self._hint_told: set[str] = self.tracker.hint_told
        # канали, про які вже сказали «Twitch не нараховує тут жодному дропу»
        self._no_drop_told: set[str] = set()

    @property
    def channels(self) -> OrderedDict[int, Channel]:
        return self.channel_selector.channels

    @property
    def paused(self) -> bool:
        return self._paused or self._schedule_blocked

    @property
    def user_paused(self) -> bool:
        """Пауза кнопкою чи через другу копію — але не за розкладом."""
        return self._paused

    @property
    def offline(self) -> bool:
        return self.api.offline

    @property
    def idle_viewing(self) -> bool:
        return self.watch_session.idle

    @property
    def current_channel(self) -> Channel | None:
        return self.watching.peek(None)

    @property
    def watching(self) -> Slot[Channel]:
        return self.watch_session.watching

    @property
    def _restart_watch(self) -> asyncio.Event:
        return self.watch_session.restart

    @property
    def watch_allowed(self) -> bool:
        return not self.paused and self._schedule_allows() and self._stage not in (
            Stage.LOAD_INVENTORY, Stage.QUIT, Stage.RESTART,
        )

    def _schedule_allows(self, now: datetime | None = None) -> bool:
        try:
            schedule = FarmSchedule.from_config(self.settings.farm_schedule)
            return schedule.allows(now or datetime.now(timezone.utc).astimezone())
        except (ValueError, TypeError, AttributeError):
            # Причину показує _sync_schedule; до того фарм уже має бути закритий.
            return False

    def _sync_schedule(self, now: datetime | None = None) -> None:
        error = ""
        try:
            schedule = FarmSchedule.from_config(self.settings.farm_schedule)
            allowed = schedule.allows(now or datetime.now(timezone.utc).astimezone())
        except (ValueError, TypeError, AttributeError) as exc:
            allowed, error = False, str(exc) or type(exc).__name__
        blocked = not allowed
        changed = self._schedule_blocked != blocked or error != self._schedule_error
        self._schedule_blocked = blocked
        if error and error != self._schedule_error:
            log.error("Некоректний розклад фарму: %s", error)
        self._schedule_error = error
        if not changed or self._stage in (Stage.QUIT, Stage.RESTART):
            return
        if not allowed:
            self.stop_watching()
            self.events.status(t("schedule_invalid") if error else t("schedule_waiting"))
            self.go(Stage.IDLE)
        elif not self._paused:
            self.go(Stage.LOAD_INVENTORY)

    async def _schedule_loop(self) -> None:
        # Монотонне очікування, але щоразу новий місцевий час: сон ПК,
        # переведення годинника й перехід на літній час не зсувають розклад.
        while not self._quitting.is_set():
            self._sync_schedule()
            if await sleep_unless(self._quitting, 1):
                return

    # ================================================================ послуги

    async def graphql(self, payload: Any, *, retries: int | None = None) -> Any:
        return await self.api.graphql(payload, retries=retries)

    async def fetch_text(self, url: str, **kwargs: Any) -> str:
        return await self.api.fetch_text(url, **kwargs)


    async def head(self, url: str, **kwargs: Any) -> int:
        return await self.api.head(url, **kwargs)

    def campaign_by_id(self, campaign_id: str) -> Campaign | None:
        return self._by_id.get(campaign_id)

    @property
    def cosmetics_wanted(self) -> bool:
        return bool(self.settings.farm_cosmetics)

    @property
    def verify_drops_enabled(self) -> bool:
        return bool(self.settings.verify_channel_drops)

    @property
    def user_id(self) -> int:
        return self.identity.user_id

    @property
    def stopping(self) -> bool:
        return self._quitting.is_set()

    # Стан оновлення переїхав у `UpdateCoordinator`, але читають його звідусіль:
    # вікно, Telegram і перевірки. Властивості лишають старі імена робочими,
    # не заводячи другої копії — синхронізувати дві копії руками вже пробували,
    # і саме там ховається «кнопку натиснули двічі».
    @property
    def _update_plan(self) -> tuple | None:
        return self.updater.plan

    @property
    def _updating(self) -> bool:
        return self.updater.updating

    @property
    def _update_problem(self) -> str | None:
        return self.updater.problem

    # ================================================================ події

    def say(self, text: str) -> None:
        self.events.log(text)

    def request_stop(self) -> None:
        self._quitting.set()
        self.go(Stage.QUIT)

    def go(self, stage: Stage) -> None:
        # ⚠️ Замовлене перечитування інвентаря не можна затерти наступним
        # кроком. Пошук каналів триває секунди, і якщо годинний таймер чи
        # відновлена мережа просили інвентар саме тоді, `go(PICK_CHANNEL)`
        # наприкінці пошуку скасовував прохання. Таймер на той час уже
        # відпрацював, перегляд лишався перерваним — і програма стояла:
        # 22–28.12 так минуло 147 годин, при живому вікні й боті.
        if stage is Stage.LOAD_INVENTORY:
            self._reload_due = True
        elif (self._reload_due and not self.paused
              and stage not in (Stage.QUIT, Stage.RESTART)):
            stage = Stage.LOAD_INVENTORY
        if self._stage is not Stage.QUIT:
            self._stage = stage
        if stage in (Stage.LOAD_INVENTORY, Stage.QUIT, Stage.RESTART):
            self.watch_session.interrupt()
        self._stage_changed.set()

    def _network_lost(self, reason: str, attempt: int) -> None:
        self.events.emit(ConnectionLost(reason=reason, attempt=attempt))

    def _network_back(self, downtime: float, attempts: int) -> None:
        self.events.emit(ConnectionRestored(downtime_seconds=downtime, attempts=attempts))
        # за час простою кампанії могли завершитись, а стріми піти офлайн
        self.go(Stage.LOAD_INVENTORY)

    # ---- зворотні виклики моделі

    def drop_changed(self, drop: Drop) -> None:
        self._emit_progress(drop, drop.minutes)

    def show_drop(self, drop: Drop, *, minus_one: bool = False) -> None:
        self._emit_progress(drop, max(0, drop.minutes - 1) if minus_one else drop.minutes)

    def _emit_progress(self, drop: Drop, minutes: int) -> None:
        """Єдина точка розсилки прогресу, із захистом від повторів.

        Один приріст приходить сюди двічі: від самого дропа й від кампанії, яка
        наприкінці ще раз показує поточний. Пам'ятаємо стан кожного дропа окремо —
        спільного «останнього значення» бракувало, бо послідовність виходить A-B-A.
        """
        state = (minutes, drop.required_minutes)
        if self._shown_progress.get(drop.id) == state:
            return
        self._shown_progress[drop.id] = state
        self.events.emit(DropProgress(
            drop_name=drop.name,
            game=drop.campaign.game.name,
            current_minutes=minutes,
            required_minutes=drop.required_minutes,
            campaign=drop.campaign.name.strip(),
        ))

    def _first_time(self, item_id: str) -> bool:
        """True, якщо цьому акаунту про нагороду чи кампанію ще не казали."""
        key = (self.identity.user_id, item_id)
        if key in self._rewards_told:
            return False
        self._rewards_told.add(key)
        return True

    def _confirmed_drops(self) -> set[str]:
        account = self.identity.user_id
        return {item for owner, item in self._rewards_told if owner == account}

    def drop_claimed(self, drop: Drop) -> None:
        campaign = drop.campaign
        # ⚠️ 31.12 Twitch підтверджував видачу Marvel Rivals, а інвентар і далі
        # віддавав `isClaimed: false`. Кожне перечитування забирало ту саму
        # нагороду знову — з повідомленням і записом в історію. Просити видачу
        # повторно не шкодить, казати про неї повторно — ні до чого.
        #
        # Причина — акаунт гри не прив'язаний: п'ять таких дропів Twitch
        # «підтвердив» по 18 разів, а дропи прив'язаних ігор — по одному. Тож
        # «Отримано» тут було б неправдою. Прив'яжуть акаунт до кінця
        # кампанії — скажемо тоді: в історію дроп ще не записано.
        if drop.needs_link:
            log.log(TRACE, f"«{drop.name}» ({campaign.game.name}) чекає на "
                           f"прив'язку акаунта гри — поки не видано")
            return
        if self._first_time(drop.id):
            self.events.emit(DropClaimed(
                drop_name=drop.name,
                game=campaign.game.name,
                rewards=drop.rewards_text(),
                drop_id=drop.id,
                account=self.identity.user_id,
            ))
            self.say(t("say_claimed", rewards=drop.rewards_text(),
                       game=campaign.game.name, taken=campaign.taken_count,
                       total=campaign.total))
        else:
            log.log(TRACE, f"Інвентар знову показав незабраним «{drop.name}» "
                           f"({campaign.game.name}), хоча видачу вже підтверджено")
        if (campaign.everything_taken and campaign.mark_reported_done()
                and self._first_time(campaign.id)):
            self.events.emit(CampaignFinished(
                campaign_name=campaign.name, game=campaign.game.name,
                campaign_id=campaign.id, account=self.identity.user_id,
            ))


    # ---- зворотні виклики каналів

    def channel_display_changed(self, channel: Channel) -> None:
        self._schedule_channel_refresh()

    def _schedule_channel_refresh(self) -> None:
        """Зливає сплеск оновлень в одну розсилку.

        Лічильник глядачів приходить по кожному з ~200 каналів окремо, і без
        злиття кожен тік перебудовував би весь список і змушував інтерфейс
        перемальовувати таблицю цілком.
        """
        if self._refresh_task is not None and not self._refresh_task.done():
            return
        self._refresh_task = self._tasks.launch(self._flush_channels())

    async def _flush_channels(self) -> None:
        await asyncio.sleep(CHANNEL_REFRESH_DELAY)
        self._publish_channels()

    def channel_state_changed(self, channel: Channel, was_live: bool) -> None:
        now_live = channel.live
        current = self.watching.peek()

        if not was_live and now_live:
            if self.should_switch_to(channel):
                self.say(t("say_live", name=channel.name))
                self.watch(channel)
            else:
                log.info(f"{channel.name} в етері")
        elif current is not None and current == channel:
            if not self.can_farm(channel):
                if not now_live:
                    self.say(t("say_offline", name=channel.name))
                    self.events.emit(StreamOffline(channel_name=channel.name))
                else:
                    log.info(f"{channel.name} більше не підходить — перемикаюсь")
                self.go(Stage.PICK_CHANNEL)
        elif not now_live:
            log.info(f"{channel.name} офлайн")
        elif self.should_switch_to(channel):
            self.watch(channel)
        channel.announce()

    # ---- знімки для інтерфейсів

    def _snapshot(self, channel: Channel) -> ChannelSnapshot:
        return ChannelSnapshot(
            id=channel.id,
            name=channel.name,
            game=channel.game.name if channel.game else None,
            viewers=channel.viewers,
            online=channel.live,
            drops_enabled=channel.drops_on,
            acl_based=channel.from_allowlist_flag,
            stream_title=channel.stream.title if channel.stream else "",
            idle=self.idle_viewing and self.watching.peek() is channel,
        )

    def _publish_channels(self) -> None:
        self.events.emit(ChannelsUpdated(
            channels=tuple(self._snapshot(c) for c in self.channels.values())
        ))

    def _campaign_snapshot(self, c: Campaign) -> CampaignSnapshot:
        # linked=c.available_to_me
        return campaign_snapshot(c)

    def _needs_rescue(self, campaign: Any) -> bool:
        return needs_rescue(campaign)

    def _weekly_report(self) -> None:
        say_fn = getattr(self, "say", None)
        if say_fn is not None:
            weekly_report(self.history, say_fn)

    def _check_link_hints(self) -> None:
        tracker = getattr(self, "tracker", None)
        told = tracker.hint_told if tracker is not None else getattr(self, "_hint_told", set())
        check_link_hints(self.campaigns, self.settings, self.events, told)

    def _check_losses(self) -> None:
        tracker = getattr(self, "tracker", None)
        told = tracker.loss_told if tracker is not None else getattr(self, "_loss_told", set())
        check_losses(self.campaigns, self.history, told, self._confirmed_drops())

    def _check_links(self) -> None:
        tracker = getattr(self, "tracker", None)
        if tracker is not None:
            tracker.check_links(self.campaigns, self.events)
        else:
            check_links(self.campaigns, self.events, getattr(self, "_link_told", set()))

    def _publish_inventory(self) -> None:
        self.events.emit(InventoryUpdated(campaigns=tuple(
            self._campaign_snapshot(c) for c in self.campaigns
        )))

    # ================================================================ вибір

    @property
    def wanted(self) -> list[Game]:
        """Ігри в порядку пріоритету."""
        return self._wanted

    @wanted.setter
    def wanted(self, games: list[Game]) -> None:
        self._wanted = games
        # Індекс будується разом зі списком і тільки тут: якби його оновлювали
        # окремим рядком, рано чи пізно хтось присвоїв би `wanted` і забув про
        # ранг — і сортування мовчки поїхало б.
        self._wanted_rank = {game: index for index, game in enumerate(games)}

    def priority_of(self, channel: Channel) -> int:
        """Менше — важливіше. Дуже велике — байдуже.

        Раніше тут стояв `list.index()` — лінійний пошук на кожен виклик, а
        викликається це як ключ сортування списків у сотні каналів.
        """
        game = channel.game
        if game is None:
            return 1 << 30
        return self._wanted_rank.get(game, 1 << 30)

    def can_farm(self, channel: Channel | None) -> bool:
        return channel_can_farm(self.campaigns, self.wanted, channel)

    def benched(self, channel: Channel) -> bool:
        return self.channel_selector.bench.is_benched(channel.name)

    def bench(self, channel: Channel) -> None:
        self.channel_selector.bench.bench(channel.name)

    def almost_there(self) -> int:
        """Скільки хвилин лишилось до нагороди на каналі, який дивимось.

        Нуль означає «нема чого доводити до кінця»: або дроп щойно взято, або
        каналу немає, або до нагороди ще далеко.
        """
        campaign = self.active_campaign()
        if campaign is None:
            return 0
        drop = campaign.next_drop
        if drop is None or drop.taken or drop.required_minutes <= 0:
            return 0
        left = drop.required_minutes - drop.minutes
        if left <= 0 or left > ALMOST_THERE_MINUTES:
            return 0
        return left

    def should_switch_to(self, channel: Channel) -> bool:
        if self.benched(channel):
            return False
        return should_switch(
            channel, self.watching.peek(), remaining=self.almost_there(),
            farmable=self.can_farm, priority=self.priority_of,
        )

    def watch(self, channel: Channel, *, announce: bool = True, idle: bool = False) -> None:
        if not self.watch_allowed:
            return
        self._follow_settings(channel)
        self.watch_session.activate(channel, idle=idle)
        self._stall_since = None
        self._stall_alerted = False
        self._delivery_failures = 0
        self.events.emit(WatchingChanged(channel=self._snapshot(channel)))
        if announce:
            self.events.status(t("idle_watching" if idle else "status_watching", name=channel.name))
        # показуємо дроп одразу: інакше в інтерфейсі понад хвилину висіло б
        # «дроп не визначено», хоча активна кампанія відома вже зараз
        if not idle and (campaign := self.active_campaign(channel)) is not None:
            if (drop := campaign.next_drop) is not None:
                drop.show()

    def _follow_settings(self, channel: Channel | None) -> None:
        """Слухати зміну гри — лише на каналі, який дивимось.

        Масово цей топік не підписуємо: він з'їдав половину місткості PubSub,
        роблячи по суті те саме, що й «стрім піднявся/впав». А от на активному
        каналі він потрібен: стрімер може перемкнути гру, не перериваючи
        трансляції, і тоді хвилини йдуть у порожнечу.
        """
        if self._live_topics:
            self.topics.unsubscribe(self._live_topics)
            self._live_topics = []
        if channel is None:
            return
        # Три точкові підписки на активний канал: зміна гри, моменти, рейди.
        # Масово їх тримати не можна — місткість PubSub жорстка.
        wanted = [
            pubsub.channel_subscription("settings", channel.id,
                                        self.on_stream_settings),
            pubsub.channel_subscription("moments", channel.id, self.on_moment),
            pubsub.channel_subscription("raid", channel.id, self.on_raid),
        ]
        self.topics.subscribe(wanted)
        self._live_topics = [item.name for item in wanted]

    def stop_watching(self) -> None:
        self._follow_settings(None)
        self.watch_session.deactivate()
        self.events.emit(WatchingChanged(channel=None))

    def active_campaign(self, channel: Channel | None = None) -> Campaign | None:
        target = self.watching.peek(channel)
        if target is None or not self.wanted:
            return None
        options = [c for c in self.campaigns if c.farmable(target)]
        return min(options, key=lambda c: c.minutes_left, default=None)

    # ================================================================ інвентар

    async def load_inventory(self) -> None:
        self.events.status(t("status_inventory"))
        snapshot = await self.inventory.load()
        self._maybe_watch_protocol()
        self._rebuild(snapshot.campaigns, snapshot.awarded)



    def _rebuild(self, raw: dict[str, dict[str, Any]],
                 awarded: dict[str, datetime]) -> None:
        campaigns = [
            Campaign(self, body, awarded)
            for body in raw.values()
            if body.get("game")
        ]
        # найважливіший критерій сортуємо останнім
        campaigns.sort(key=lambda c: c.running, reverse=True)
        campaigns.sort(key=lambda c: c.opens_at if c.not_started else c.closes_at)
        campaigns.sort(key=lambda c: c.available_to_me, reverse=True)

        self.campaigns = campaigns
        self._by_id = {c.id: c for c in campaigns}
        self._drops = {d.id: d for c in campaigns for d in c.all_drops}
        self._shown_progress.clear()

        soon = datetime.now(timezone.utc) + timedelta(hours=1)
        moments: set[datetime] = set()
        for campaign in campaigns:
            if campaign.farmable_before(soon):
                moments.update(campaign.moments)
        now = datetime.now(timezone.utc)
        self._upcoming = deque(sorted(m for m in moments if m > now))

        if self._upkeep_task is not None and not self._upkeep_task.done():
            self._upkeep_task.cancel()
        self._upkeep_task = self._tasks.launch(self._upkeep())
        self._publish_inventory()
        self._check_deadlines()
        self._check_watchlist()
        self._check_links()
        self._check_losses()
        self._check_link_hints()
        self._weekly_report()
        if self.settings.drop_images:
            # У фоні: картинки — прикраса, і чекати на них перед фармом безглуздо
            self._tasks.launch(self._fetch_images())

    async def _fetch_images(self) -> None:
        urls: list[str] = []
        for campaign in self.campaigns:
            urls.append(campaign.image)
            for drop in campaign.all_drops:
                urls.extend(reward.image for reward in drop.rewards)
        added = await self.images.fetch_all(urls)
        if added:
            # список перемальовується вже з картинками
            self._publish_inventory()

    def _check_deadlines(self) -> None:
        tracker = getattr(self, "tracker", None)
        reported = (
            tracker.risk_reported
            if tracker is not None
            else getattr(self, "_risk_reported", set())
        )
        check_deadlines(self.campaigns, self.events, reported)

    def _check_watchlist(self) -> None:
        snapshot_fn = getattr(self, "_campaign_snapshot", campaign_snapshot)
        check_watchlist(
            self.campaigns,
            self.settings.watch_games,
            self.seen,
            self.events,
            snapshot_builder=snapshot_fn,
        )

    async def find_streams(self, game: Game, *, limit: int = 20) -> list[Channel]:
        return await self.channel_selector.find_streams(game, limit=limit)

    async def check_many(self, channels: list[Channel]) -> None:
        await self.channel_selector.check_many(channels)

    # ================================================================ PubSub

    @guard_task
    async def on_stream_state(self, channel_id: int, message: dict[str, Any]) -> None:
        channel = self.channels.get(channel_id)
        if channel is None:
            return
        kind = message["type"]
        if kind == "viewcount":
            if channel.live:
                channel.viewers = message["viewers"]
                channel.announce()
            else:
                channel.expect_live()
        elif kind == "stream-down":
            watched = self.watching.peek() == channel
            channel.mark_dark()
            if watched:
                self.events.emit(StreamOffline(channel_name=channel.name))
        elif kind == "stream-up":
            channel.expect_live()

    @guard_task
    async def on_stream_settings(self, channel_id: int, message: dict[str, Any]) -> None:
        channel = self.channels.get(channel_id)
        if channel is None:
            return
        if message.get("old_game") != message.get("game"):
            log.log(TRACE, f"{channel.name}: гра {message['old_game']} → {message['game']}")
        # затримка всередині зливає кілька змін поспіль в одну перевірку
        channel.expect_live()

    @guard_task
    async def on_drop_event(self, _user_id: int, message: dict[str, Any]) -> None:
        kind = message["type"]
        if kind not in ("drop-progress", "drop-claim"):
            return
        drop = self._drops.get(message["data"]["drop_id"])
        watching = self.watching.peek()

        if kind == "drop-progress":
            if drop is not None and drop.farmable(watching):
                drop.set_counted(message["data"]["current_progress_min"])
            return

        if drop is None:
            log.error("Клейм для невідомого дропа")
            return
        drop.note_claim_id(message["data"]["drop_instance_id"])
        campaign = drop.campaign
        await drop.take()
        drop.show()

        # наступний дроп стартує за 4–20 с; чекаємо, поки Twitch перемкнеться
        await asyncio.sleep(4)
        if watching is not None:
            for _ in range(8):
                try:
                    context = await self.graphql(
                        protocol.CURRENT_DROP(channelID=str(watching.id))
                    )
                    session = context["data"]["currentUser"]["dropCurrentSession"]
                except ApiError:
                    break
                if session is None or session["dropID"] != drop.id:
                    break
                await asyncio.sleep(2)

        if campaign.farmable(watching):
            self._restart_watch.set()
        else:
            self.go(Stage.LOAD_INVENTORY)

    @guard_task
    async def on_notification(self, _user_id: int, message: dict[str, Any]) -> None:
        if message["type"] != "create-notification":
            return
        body = message["data"]["notification"]
        if body["type"] in (
            "user_drop_reward_reminder_notification",
            "quests_viewer_reward_campaign_earned_emote",
        ):
            self.go(Stage.LOAD_INVENTORY)
            await self.graphql(protocol.DROP_NOTIFICATION_DELETE(input={"id": body["id"]}))

    @guard_task
    async def on_points(self, _user_id: int, message: dict[str, Any]) -> None:
        """Забирає бонус channel points.

        Дістається майже безкоштовно: канал ми й так дивимось, підписку й так
        тримаємо — лишається обробити ще один топік.
        """
        if message["type"] != "claim-available":
            return
        claim = message["data"]["claim"]
        try:
            await self.graphql(protocol.CLAIM_POINTS(input={
                "claimID": claim["id"],
                "channelID": str(claim["channel_id"]),
            }))
            log.log(TRACE, "Забрано бонус channel points")
        except (ApiError, Exception) as error:
            log.log(TRACE, f"Бонус поінтів не забрався: {error}")

    async def on_moment(self, _channel_id: int, message: dict[str, Any]) -> None:
        """Забирає community moment — разову нагороду за присутність в ефірі.

        Стрімер вмикає «момент» вручну, і той, хто дивиться саме тоді, отримує
        значок. Пропустити його легко: він живе хвилини й ніде більше не
        повторюється.
        """
        if message.get("type") != "active":
            return
        moment = str(message.get("data", {}).get("moment_id") or "")
        if not moment:
            return
        try:
            await self.graphql(protocol.CLAIM_MOMENT(input={"momentID": moment}))
            log.info("Забрано community moment")
        except Exception as error:
            log.log(TRACE, f"Момент не забрався: {error}")

    async def on_raid(self, _channel_id: int, message: dict[str, Any]) -> None:
        """Приєднується до рейду каналу, який дивимось.

        ⚠️ Це не забирає нас із фарму: рейд означає, що канал уже закінчив
        ефір, тобто дропи там усе одно припинились. Приєднання дає нагороду за
        участь і нічого не коштує.
        """
        if message.get("type") not in ("raid_go_v2", "raid_update_v2"):
            return
        raid = str(message.get("raid", {}).get("id") or "")
        if not raid or raid == self._joined_raid:
            return
        self._joined_raid = raid
        try:
            await self.graphql(protocol.JOIN_RAID(input={"raidID": raid}))
            log.info("Приєднались до рейду")
        except Exception as error:
            log.log(TRACE, f"До рейду не приєднались: {error}")

    # ================================================================ перегляд

    def _counts_here(self, campaign: Campaign, channel: Channel) -> bool:
        """Чи зараховує ця кампанія перегляд цього каналу.

        Ширше за `campaign.farmable(channel)`: турнірна трансляція стоїть у
        категорії гри, а зараховується в кампанію події («Special Events»), і
        за категорією та кампанія не проходить. Але канал є в її списку — а це
        і є дозвіл Twitch. Без цього детектор застою не бачив хвилин, які
        реально набігали: 15.08 EWC Platinum ріс щохвилини, а тривога била
        кожні десять.
        """
        return campaign.farmable(channel) or (
            channel in campaign.channels
            and campaign.farmable(channel, ignore_channel_state=True)
        )

    def _progress_mark(self) -> int | None:
        """Скільки хвилин Twitch підтвердив по всьому, що зараз фармиться.

        Саме по всьому, а не по одному «активному» дропу. Кампаній тієї самої
        гри буває кілька одночасно, Twitch зараховує перегляд котрійсь із них,
        а `active_campaign` обирає за найменшим залишком — і легко вказує на ту,
        що стоїть. Тоді детектор бачив нерухому позначку й бив тривогу, поки
        сусідня кампанія спокійно росла щохвилини. Спіймано на живому:
        одна йшла 2/60 → 9/60, друга стояла на 151/180, тривога — про другу.
        """
        channel = self.watching.peek(None)
        if channel is None or not self.wanted:
            return None
        counted = [
            drop.counted_minutes
            for campaign in self.campaigns if self._counts_here(campaign, channel)
            for drop in campaign.all_drops
            if drop.farmable(channel, ignore_channel_state=True)
        ]
        if not counted:
            return None
        # Лише підтверджені Twitch хвилини. Якщо брати `minutes`, туди входять
        # і домальовані наосліп — а їх додає щохвилини саме той шлях, яким
        # майнер іде, коли Twitch мовчить. Позначка щоразу мінялась би, і
        # застій маскував би сам себе: лічильник скидався в нуль, тривога
        # не спрацьовувала жодного разу.
        return sum(counted)

    @guard_task(vital=True)
    async def _watch_loop(self) -> None:
        await self.watch_session.run()

    def _refresh_completed_drops(self, channel: Channel, *, now: float | None = None) -> bool:
        """Перечитати серверний стан завершеного дропа навіть без PubSub."""
        completed = self.watch_session.pending_completions(
            self.campaigns, channel, self._counts_here, now=now,
        )
        if not completed:
            return False
        for drop in completed:
            # self у кеші деталей може ще казати «не забрано». Для цього
            # дропа потрібні свіжі self і gameEventDrops з інвентаря.
            self.inventory.invalidate(drop.campaign.id)
        log.info(
            "Дроп досяг потрібних хвилин — перевіряю видачу в інвентарі: "
            + ", ".join(drop.name for drop in completed)
        )
        self.stop_watching()
        self.go(Stage.LOAD_INVENTORY)
        return True

    async def _confirm_progress(self, channel: Channel, *,
                                valid: Callable[[], bool] | None = None) -> bool:
        """Питає Twitch, скільки він нам нарахував. False — не вдалось.

        Кожен вихід із False лишає слід у журналі. Без цього чотири різні
        причини мовчання виглядають однаково, а від них залежить, чи вважати
        зупинку приросту застоєм: «Twitch не віддав сесію» і «Twitch рахує
        іншу гру» — стани зовсім різної ваги.
        """
        try:
            context = await self.graphql(protocol.CURRENT_DROP(channelID=str(channel.id)))
            session = context["data"]["currentUser"]["dropCurrentSession"]
        except (ApiError, Aborted) as error:
            log.log(TRACE, f"Підтвердження не вдалось: {type(error).__name__}")
            return False
        if valid is not None and not valid():
            log.log(TRACE, "Відкидаю підтвердження попередньої сесії перегляду")
            return False
        if session is None:
            log.log(TRACE, "Twitch не віддав поточну сесію дропа")
            return False
        if self.elsewhere.note(session, channel.id):
            self.events.emit(TwinSuspected())
        if not session["dropID"]:
            # ⚠️ Сесія є, дропа в ній немає — Twitch зарахував хвилину, але
            # ЖОДНОМУ дропу. Майже завжди це канал без увімкнених дропів:
            # стрімер грає потрібну гру, а нагород не роздає.
            #
            # Домальовувати тут не можна, і це не педантизм. 18–21.10 саме
            # ця гілка йшла в `_estimate_progress` щохвилини: лічильник ріс
            # 1, 2, 3 … 11, у вікні було видно рух, а на боці Twitch стояв
            # нуль. 21.10 о 23:08 Twitch уперше віддав справжній дроп, і
            # намальовані 11 хвилин обвалились на 1. Людина два дні бачила
            # фарм, якого не було, — і дізналась про це лише тому, що
            # прогрес стрибнув назад.
            self._warn_no_drop(channel)
            return True
        drop = self._drops.get(session["dropID"])
        if drop is None:
            log.log(TRACE, f"Twitch звітує невідомий нам дроп {session['dropID']}")
            await self._sync_counted(channel)
            return False
        if drop.taken:
            # Кілька секунд після клейму Twitch віддає щойно забраний дроп як
            # поточний: його сесія перемикається на наступний із запізненням.
            # Це нормальний стан, а не чужий перегляд — чекаємо наступного
            # підтвердження без непідтверджених хвилин.
            log.log(TRACE, f"Twitch ще звітує забраний дроп «{drop.name}»")
            return False
        if not drop.farmable(channel):
            if channel in drop.campaign.channels:
                # Той самий канал роздає кілька кампаній, а сесія дропа в Twitch
                # одна: після клейму він перемкнувся на сусідню й рахує тепер їй.
                # Наш дроп тут не росте — і домальовувати йому хвилини наосліп
                # не можна, бо це вигадка: 15.08 так намалювалось 25 хвилин, яких
                # на боці Twitch не існувало. Записуємо правду про ту кампанію,
                # яку він насправді рахує, і кажемо про це прямо.
                drop.set_counted(session["currentMinutesWatched"])
                self._counted_elsewhere = drop.campaign.game.name
                log.log(
                    TRACE,
                    f"{channel.name} зараховується в «{drop.campaign.game.name}», "
                    f"не в те, що ми фармимо"
                )
                return True
            # Twitch рахує кампанію, до якої наш канал не належить — майже
            # напевно цим акаунтом хтось дивиться Twitch вручну
            here = f"{channel.name} ({channel.game})" if channel.game else channel.name
            log.warning(
                f"Twitch зараховує «{drop.campaign.game.name}», "
                f"а ми дивимось {here} — схоже на паралельний перегляд"
            )
            return False
        self._counted_elsewhere = ""
        drop.set_counted(session["currentMinutesWatched"])
        return True

    async def _sync_counted(self, channel: Channel) -> None:
        """Дізнатись свої хвилини з інвентаря, коли сесія каже про чужий дроп.

        Є дроп, який Twitch рахує на каналах усіх ігор і не показує у списку
        кампаній (у грудні — 7409 хвилин із 20). Поки він у сесії, про свій
        прогрес ми дізнаємось лише з PubSub, а той приходить ривками, часом
        раз на шість хвилин. Детектор бачив тишу й бив тривогу: 31.12 —
        сімнадцять разів за ніч, коли фарм ішов хвилина в хвилину.
        """
        now = monotonic()
        if now - self._counted_synced < COUNTED_SYNC_EVERY:
            return
        self._counted_synced = now
        try:
            answer = await self.graphql(protocol.INVENTORY())
            started = answer["data"]["currentUser"]["inventory"]["dropCampaignsInProgress"]
        except (ApiError, Aborted) as error:
            log.log(TRACE, f"Хвилини з інвентаря не прочитано: {type(error).__name__}")
            return
        for body in started or []:
            campaign = self._by_id.get(body["id"])
            # Лише найближчий дроп: `set_counted` зсуває всю кампанію, і
            # різні значення сусідів зсували б її туди-сюди.
            drop = campaign.next_drop if campaign is not None else None
            if campaign is None or drop is None or not self._counts_here(campaign, channel):
                continue
            for item in body.get("timeBasedDrops") or []:
                minutes = (item.get("self") or {}).get("currentMinutesWatched") or 0
                if item["id"] == drop.id and minutes > drop.counted_minutes:
                    drop.set_counted(minutes)

    def _warn_no_drop(self, channel: Channel) -> None:
        """Twitch рахує перегляд, але не нараховує його жодному дропу.

        Кажемо один раз на канал: повторювати щохвилини — значить залити
        журнал так, що в ньому не знайдеться нічого іншого. Але змовчати теж
        не можна: ззовні це виглядає як «програма фармить», а насправді
        години йдуть у нікуди.
        """
        told: set[str] = getattr(self, "_no_drop_told", set())
        if channel.name in told:
            return
        told.add(channel.name)
        self._no_drop_told = told
        hint = (
            ""
            if self.verify_drops_enabled
            else " Увімкніть «перевіряти дропи на каналі» в налаштуваннях —"
                 " інакше канали беруться за грою, без перевірки нагород."
        )
        log.warning(
            f"{channel.name}: Twitch зараховує перегляд, але не нараховує його "
            f"жодному дропу — схоже, на каналі дропи вимкнені.{hint}"
        )


    def _note_delivery_failed(self, channel: Channel) -> None:
        current = getattr(self, "_delivery_failures", 0)
        failures, should_bench = note_delivery_failed(channel.name, current, self.events)
        self._delivery_failures = failures
        if should_bench:
            self.bench(channel)
            self._restart_watch.set()

    def _note_delivery_ok(self, channel: Channel) -> None:
        current = getattr(self, "_delivery_failures", 0)
        self._delivery_failures = note_delivery_ok(channel.name, current, self.events)

    def _check_stall(self, before: int | None, channel: Channel,
                     *, now: float | None = None) -> None:
        after = self._progress_mark()
        detector = getattr(self, "stall_detector", None)
        if detector is None:
            detector = StallDetector(
                stall_since=getattr(self, "_stall_since", None),
                stall_alerted=getattr(self, "_stall_alerted", False),
            )
        else:
            detector.stall_since = getattr(self, "_stall_since", detector.stall_since)
            detector.stall_alerted = getattr(self, "_stall_alerted", detector.stall_alerted)

        detector.check(
            before=before,
            after=after,
            channel_name=channel.name,
            events=self.events,
            counted_elsewhere=getattr(self, "_counted_elsewhere", ""),
            now=now,
        )
        self._stall_since = detector.stall_since
        self._stall_alerted = detector.stall_alerted

    def _maybe_watch_protocol(self) -> None:
        """Раз на добу — і у фоні: перевірка не має затримувати читання інвентаря."""
        if not self.settings.check_updates:
            # та сама галочка, що й для оновлень: людина сказала «не ходи в
            # мережу без потреби» — сторожа теж додаткові запити
            return
        now = monotonic()
        if self._protocol_checked and now - self._protocol_checked < PROTOCOL_PROBE_EVERY:
            return
        self._protocol_checked = now
        self._tasks.launch(self._watch_protocol())

    def _probe_variables(self) -> dict[str, dict[str, Any]]:
        channels_map = getattr(self, "channels", None)
        fallback = next(iter(channels_map.values()), None) if channels_map else None
        watching = getattr(self, "watching", None)
        watching_ch = watching.peek(None) if watching is not None else None
        return build_probe_variables(
            identity=getattr(self, "identity", None),
            campaigns=getattr(self, "campaigns", ()),
            watching_channel=watching_ch,
            fallback_channel=fallback,
        )

    async def probe_protocol(self) -> tuple[list[str], list[str]]:
        return await probe_queries(
            self.graphql, self._probe_variables(), pause=PROTOCOL_PROBE_PAUSE,
        )


    async def _watch_protocol(self) -> None:
        """Раз на добу питає, чи живі наші запити.

        Хеші persisted-запитів Twitch колись зміняться, і без цієї перевірки це
        виглядало б як безкінечні самоперезапуски ядра з невиразною причиною —
        день на розбирання.
        """
        if not self.campaigns:
            return
        dead, skipped = await self.probe_protocol()
        if skipped:
            log.log(TRACE, f"Не перевірено (немає стану): {skipped}")
        if not dead:
            log.log(TRACE, "Запити Twitch на місці")
            return
        checked = len(protocol.READ_ONLY_QUERIES) - len(skipped)
        storm = checked > 1 and len(dead) == checked
        if storm:
            log.warning(
                "Twitch не знає жодного з наших запитів — схоже на скид кешу "
                "на його боці, а не на зміну хешів"
            )
        else:
            log.error(
                f"Twitch не знає запитів: {', '.join(dead)}. "
                f"Хеші в protocol.py треба оновити"
            )
        self.events.emit(ProtocolStale(operations=tuple(dead), storm=storm))

    @guard_task(vital=True)
    async def _upkeep(self) -> None:
        """Прокидається на межі активності кампаній і раз на годину.

        Прочитаний інвентар запускає цю таску наново (`_rebuild`). Якщо ж його
        чомусь так і не прочитали, вона нагадає ще раз за годину: разовий
        таймер, прохання якого загубилось, означав програму, яка вже ніколи
        сама не прокинеться.
        """
        while True:
            await self._until_reload_time()
            self.go(Stage.LOAD_INVENTORY)

    async def _until_reload_time(self) -> None:
        horizon = datetime.now(timezone.utc) + timedelta(hours=1)
        while True:
            now = datetime.now(timezone.utc)
            if now >= horizon:
                return
            target = horizon
            while self._upcoming and self._upcoming[0] <= target:
                target = self._upcoming.popleft()
            await asyncio.sleep(max(0.0, (target - now).total_seconds()))
            if datetime.now(timezone.utc) >= horizon:
                return
            if target != horizon:
                self.go(Stage.DROP_CHANNELS)

    # ================================================================ вхід

    async def _sign_in(self) -> str:
        from auth.flow import browser_login
        return await browser_login(
            client_id=self.api.client.client_id,
            browser_path=self.settings.browser_path,
            say=self.say,
            announce=self._ask_to_login,
            poll=self._login_commands,
        )

    def _ask_to_login(self) -> None:
        self.events.status(t("tray_login"))
        self.events.emit(LoginRequired())

    def _login_commands(self) -> bool:
        """Команди, що прийшли під час входу. True — людина просить ще раз.

        Головний цикл на вході ще не крутиться, тож без цього «Вимкнути» і
        «Перечитати інвентар» лежали б у черзі, доки людина не увійде.
        """
        pending = self.control.drain_pending()
        for command in pending:
            self._apply(command)
        if self.stopping:
            raise Quit()
        return any(command.type in (CommandType.RELOAD, CommandType.RESUME)
                   for command in pending)

    # ================================================================ команди

    def _drain_commands(self) -> None:
        for command in self.control.drain_pending():
            self._apply(command)

    def _apply(self, command: Command) -> None:
        kind = command.type
        if kind is CommandType.PAUSE:
            self._paused = True
            self.stop_watching()
            self.events.status(t("status_paused"))
            self.go(Stage.IDLE)
        elif kind is CommandType.RESUME:
            self._paused = False
            self.yielded_to = ""
            self._sync_schedule()
            if self._schedule_blocked:
                self.events.status(t("schedule_invalid") if self._schedule_error
                                   else t("schedule_waiting"))
                self.go(Stage.IDLE)
            else:
                self.go(Stage.LOAD_INVENTORY)
        elif kind is CommandType.SCHEDULE_CHANGED:
            self._sync_schedule()
        elif kind is CommandType.IDLE_CHANGED:
            self.idle_channels.invalidate()
            if self.watch_session.idle:
                self.stop_watching()
            self.go(Stage.LOAD_INVENTORY)
        elif kind is CommandType.RELOAD:
            self.inventory.invalidate()
            self.go(Stage.LOAD_INVENTORY)
        elif kind is CommandType.SHUTDOWN:
            self.request_stop()
        elif kind is CommandType.REBOOT:
            self.reboot_requested = True
            self.say(t("say_reboot"))
            self.request_stop()
        elif kind is CommandType.APPLY_UPDATE:
            self._tasks.launch(self._apply_update())
        elif kind is CommandType.SWITCH:
            self._switch_by_name(command.argument)
        elif kind in (CommandType.SHOW_WINDOW, CommandType.HIDE_WINDOW):
            # вікном розпоряджається інтерфейс, ядро лише переказує прохання
            self.events.emit(
                WindowVisibility(visible=kind is CommandType.SHOW_WINDOW)
            )
        elif kind in (CommandType.PRIORITY_ADD, CommandType.PRIORITY_REMOVE):
            self._edit_list("priority", command)
        elif kind in (CommandType.EXCLUDE_ADD, CommandType.EXCLUDE_REMOVE):
            self._edit_list("exclude", command)

    # ---- друга копія програми

    def stand_down(self, host: str, *, main: bool = False) -> None:
        """Поступитись фармом копії на іншому комп'ютері."""
        self._apply(Command(CommandType.PAUSE))
        self.yielded_to = host
        self.events.emit(TwinPaused(host=host, main=main))

    def stand_up(self) -> None:
        """Та копія закрилась — фармимо знову тут."""
        host = self.yielded_to
        self._apply(Command(CommandType.RESUME))
        self.events.emit(TwinResumed(host=host))

    def _switch_by_name(self, wanted: str) -> None:
        target = wanted.strip().lower()
        for channel in self.channels.values():
            if target in (channel.login.lower(), channel.name.lower()):
                if self.can_farm(channel):
                    self.watch(channel)
                else:
                    self.say(t("say_switch_bad", name=channel.name))
                return
        self.say(t("say_switch_missing", wanted=wanted))

    def _edit_list(self, field: str, command: Command) -> None:
        current = list(getattr(self.settings, field))
        adding = command.type in (CommandType.PRIORITY_ADD, CommandType.EXCLUDE_ADD)
        if adding and command.argument not in current:
            current.append(command.argument)
        elif not adding and command.argument in current:
            current.remove(command.argument)
        setattr(self.settings, field, current)
        self.settings.save()
        self.go(Stage.LOAD_INVENTORY)

    # ================================================================ цикл

    async def run(self) -> None:
        """Головний цикл із самовідновленням.

        Twitch — рухома ціль: викидає хеші запитів із кешу, віддає 5xx, змінює
        поведінку. Будь-яка така несподіванка раніше вбивала застосунок, і майнер
        зникав серед ночі. Тепер ядро підіймається саме, а користувач дізнається
        про це подією, а не з тиші.
        """
        pause = RESTART_PAUSE.total_seconds()
        if (broken := self.settings.take_broken()) is not None:
            self.say(t("settings_broken", path=broken))
        while True:
            try:
                await self._cycle()
                return
            except Restart:
                await self.shutdown()
            except (Quit, Aborted):
                return
            except asyncio.CancelledError:
                raise
            except Exception as error:
                if self.stopping:
                    return
                log.exception("Ядро впало, перезапускаю")
                # Людині — сам текст, без назви класу винятку: «ApiError:» на
                # початку рядка нічого їй не каже, а виглядає як поломка
                # програми. Тип нікуди не дівається — він лишається в
                # `traceback` і в журналі вище. Порожній текст буває у винятків
                # без повідомлення (той же KeyError), тоді тип — усе, що є.
                self.events.emit(MinerError(
                    message=str(error).strip() or type(error).__name__,
                    traceback=describe_exception(error),
                ))
                self.say(t("say_crash", error=type(error).__name__, pause=pause))
                await self.shutdown()
                if await sleep_unless(self._quitting, pause):
                    return

    async def _cycle(self) -> None:
        # До входу, а не після: коли вхід зламано, виправлення приходить саме
        # оновленням, і людина має про нього дізнатись.
        self._tasks.launch(self._check_updates())
        await self.identity.ensure()
        self.events.emit(LoggedIn(user_id=self.identity.user_id))
        await self.topics.start()

        self.watch_session.start()
        self._tasks.launch(self._schedule_loop())
        self._tasks.launch(self._idle_upkeep())

        user = self.identity.user_id
        self.topics.subscribe([
            pubsub.user_subscription("drops", user, self.on_drop_event),
            pubsub.user_subscription("notifications", user, self.on_notification),
            pubsub.user_subscription("points", user, self.on_points),
        ])

        self._full_sweep = False
        self.go(Stage.LOAD_INVENTORY)

        while True:
            self._drain_commands()
            self._sync_schedule()

            if self._stage is Stage.QUIT:
                self.events.status(t("status_stopping"))
                self.events.emit(MinerStopped(reason="Запит користувача"))
                return
            if self._stage is Stage.RESTART:
                raise Restart()

            if self.paused and self._stage is not Stage.IDLE:
                self.go(Stage.IDLE)
            if self._stage is Stage.IDLE:
                key = ("status_paused" if self._paused else
                       "schedule_invalid" if self._schedule_error else
                       "schedule_waiting" if self._schedule_blocked else "status_waiting")
                self.events.status(t(key))
                self.stop_watching()
                self._stage_changed.clear()
            elif self._stage is Stage.LOAD_INVENTORY:
                self._reload_due = False
                await self.topics.start()
                await self.load_inventory()
                self.settings.save()
                self.go(Stage.PICK_GAMES)
            elif self._stage is Stage.PICK_GAMES:
                await self._pick_games()
            elif self._stage is Stage.DROP_CHANNELS:
                self._drop_stale_channels()
            elif self._stage is Stage.FIND_CHANNELS:
                await self._find_channels()
            elif self._stage is Stage.PICK_CHANNEL:
                self._pick_channel()
            elif self._stage is Stage.FIND_IDLE_CHANNELS:
                await self._pick_idle_channel()

            # прокидаємось на зміну стану або на команду — саме на подію, а не
            # за таймером: опитування змушувало цикл переграти поточний стан
            # і сипати повтореннями статусу
            await race(self._stage_changed.wait(), self.control.wait())

    # ---- окремі кроки

    async def _pick_games(self) -> None:
        for campaign in self.campaigns:
            if campaign.not_started:
                continue
            for drop in campaign.all_drops:
                if drop.ready_to_take:
                    await drop.take()

        mode: FarmMode = self.settings.farm_mode
        now = datetime.now(timezone.utc)
        soon = now + SELECTION_LOOKAHEAD
        policy = SelectionPolicy(
            mode=mode, priority=tuple(self.settings.priority),
            excluded=frozenset(self.settings.exclude), skip_hopeless=self.settings.skip_hopeless,
            items_first=self.settings.items_first,
        )
        # Придатність лишається відповідальністю моделі. Політика отримує
        # готові значення після claim, не Miner і не callbacks із мережею.
        candidates = [CampaignCandidate(
            id=c.id, name=c.name, game=c.game, closes_at=c.closes_at,
            slack=c.slack if mode is FarmMode.TIGHTEST_FIT else 0.0,
            linked=c.linked if mode is FarmMode.LINKED_ONLY else False,
            has_real_item=c.has_real_item if mode is FarmMode.LINKED_ONLY else False,
            hopeless=c.hopeless if policy.skip_hopeless else False,
            eligible=c.farmable_before(soon), rescue=self._needs_rescue(c),
            item_left=c.item_left,
        ) for c in self.campaigns]
        result = select_games(candidates, policy, now=now)
        for skipped in result.skipped:
            if skipped.reason is SkipReason.HOPELESS:
                candidate = skipped.campaign
                log.info(
                    f"Пропускаю «{candidate.name}» ({candidate.game.name}): "
                    f"жоден дроп не встигнути до кінця кампанії"
                )
        self.wanted = list(result.games)
        self._full_sweep = True
        self._restart_watch.set()
        self.go(Stage.DROP_CHANNELS)

    async def _check_updates(self) -> None:
        """На старті і далі двічі на добу, поки галочка не знята."""
        await self.updater.check_updates()

    async def _check_updates_once(self) -> None:
        await self.updater.check_updates_once()

    def _update_check_failed(self, error: Exception) -> None:
        updater = getattr(self, "updater", None)
        if updater is None:
            updater = UpdateCoordinator(self)
            self.updater = updater
        updater._update_check_failed(error)

    def _offer_update(self, manifest: Any, items: list) -> None:
        updater = getattr(self, "updater", None)
        if updater is None:
            updater = UpdateCoordinator(self)
            self.updater = updater
        updater.offer_update(manifest, items)

    async def _apply_update(self) -> None:
        updater = getattr(self, "updater", None)
        if updater is None:
            updater = UpdateCoordinator(self)
            self.updater = updater
        await updater.apply_update()



    def _drop_stale_channels(self) -> None:
        self.events.status(t("status_cleanup"))
        doomed = self.channel_selector.remove_stale(self.wanted, full_sweep=self._full_sweep)
        self._full_sweep = False
        if doomed:
            self.topics.unsubscribe(pubsub.channel_topic_names(c.id for c in doomed))
            for channel in doomed:
                channel.forget()
            self._publish_channels()
        if self.wanted:
            self.go(Stage.FIND_CHANNELS)
        else:
            self.say(t("say_no_campaigns"))
            self.go(Stage.FIND_IDLE_CHANNELS if self.settings.idle_enabled else Stage.IDLE)

    async def _find_channels(self) -> None:
        self.events.status(t("status_searching"))
        spare = await self.channel_selector.discover(
            self.campaigns, self.wanted, self.priority_of, now=datetime.now(timezone.utc),
        )
        if spare:
            self.topics.unsubscribe(pubsub.channel_topic_names(c.id for c in spare))

        # Тільки «стрім піднявся/впав». Зміну гри слухаємо окремо й лише на
        # тому каналі, який дивимось, — це вдвічі збільшує, скільки каналів
        # узагалі влазить у поле зору.
        self.topics.subscribe([
            pubsub.channel_subscription("state", channel_id, self.on_stream_state)
            for channel_id in self.channels
        ])
        self._publish_channels()

        # канал, який дивились, міг не пережити переоблік
        current = self.watching.peek()
        if current is not None:
            replacement = self.channels.get(current.id)
            if replacement is not None and self.can_farm(replacement):
                self.watch(replacement, announce=False)
            else:
                self.stop_watching()
        self.go(Stage.PICK_CHANNEL)

    def _pick_channel(self) -> None:
        self.events.status(t("status_picking"))
        for channel in sorted(self.channels.values(), key=self.priority_of):
            if self.should_switch_to(channel):
                self.watch(channel)
                self._stage_changed.clear()
                return
        current = self.watching.peek()
        if current is not None and self.can_farm(current):
            self.events.status(t("status_watching", name=current.name))
            self._stage_changed.clear()
            return
        self.say(t("say_no_channel"))
        self.go(Stage.FIND_IDLE_CHANNELS if self.settings.idle_enabled else Stage.IDLE)

    async def _pick_idle_channel(self) -> None:
        if self.paused or not self.settings.idle_enabled or not self.settings.idle_channels:
            self.go(Stage.IDLE)
            return
        logins = list(self.settings.idle_channels)
        channels = await self.idle_channels.refresh(logins)
        if (self.paused or self._stage is not Stage.FIND_IDLE_CHANNELS
                or not self.settings.idle_enabled or logins != self.settings.idle_channels):
            return
        for channel in channels:
            if channel.live and not self.benched(channel):
                self.watch(channel, idle=True)
                self._stage_changed.clear()
                return
        self.events.status(t("idle_no_channel"))
        self.go(Stage.IDLE)

    async def _idle_upkeep(self) -> None:
        while not await sleep_unless(self._quitting, IDLE_REFRESH_SECONDS):
            # Без переобліку простій міг би тримати канал аж до годинного тіку.
            if (self.settings.idle_enabled and not self.paused
                    and (self.watch_session.idle or self._stage is Stage.IDLE)):
                self.go(Stage.LOAD_INVENTORY)

    # ================================================================ зупинка

    async def shutdown(self) -> None:
        self.stop_watching()
        await self.watch_session.shutdown()
        for task in (self._upkeep_task, self._refresh_task):
            if task is not None:
                task.cancel()
        self._upkeep_task = self._refresh_task = None
        self._tasks.cancel_all()
        await self.topics.stop(forget_topics=True)
        await self.api.close()
        self.campaigns.clear()
        self._by_id.clear()
        self._drops.clear()
        self.channels.clear()
        self.idle_channels.clear()
        self.wanted.clear()
        self._upcoming.clear()
        self._shown_progress.clear()
        self.identity.clear()
        await self.events.drain()
