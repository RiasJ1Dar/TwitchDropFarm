"""Шина подій і шина команд.

Ядро емітить типізовані події й нічого не знає про споживачів. GUI, Telegram і логер —
три рівноправні підписники. Зворотний напрямок (команди від Telegram чи GUI до ядра) іде
окремою `ControlBus`, щоб залежність лишалась односторонньою.
"""
from __future__ import annotations

import asyncio
import inspect
import logging
from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum, auto
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from yarl import URL

logger = logging.getLogger("TwitchDrops")


# ================================================================ події

@dataclass(frozen=True)
class Event:
    """Базовий клас усіх подій."""

    at: datetime = field(default_factory=datetime.now, init=False, compare=False)


# ---- життєвий цикл і авторизація

@dataclass(frozen=True)
class StatusChanged(Event):
    """Одноряд­ковий стан для рядка статусу: «дивимось X», «оновлюємо інвентар»…"""
    text: str


@dataclass(frozen=True)
class LogLine(Event):
    """Рядок для журналу в інтерфейсі."""
    text: str


@dataclass(frozen=True)
class LoginRequired(Event):
    """Потрібна участь людини: відкрити браузер і підтвердити код."""
    verification_uri: URL | str
    user_code: str


@dataclass(frozen=True)
class LoggedIn(Event):
    user_id: int


@dataclass(frozen=True)
class MinerStarted(Event):
    """Майнер піднявся. Потрібна саме як подія: при автозапуску в трей вікна не
    видно, і без сповіщення незрозуміло, чи програма взагалі стартувала."""
    version: str
    tray: bool


@dataclass(frozen=True)
class MinerError(Event):
    message: str
    traceback: str = ""


@dataclass(frozen=True)
class MinerStopped(Event):
    reason: str


@dataclass(frozen=True)
class ConnectionLost(Event):
    """Мережа зникла. Майнер не падає — переходить у режим перепідключення."""
    reason: str
    attempt: int


@dataclass(frozen=True)
class ConnectionRestored(Event):
    """Мережа повернулась; ядро перечитує інвентар, бо за час простою все могло змінитись."""
    downtime_seconds: float
    attempts: int


# ---- канали і перегляд

@dataclass(frozen=True)
class ChannelsUpdated(Event):
    """Повний перелік каналів у полі зору. Кожен елемент — легкий знімок, не сам об'єкт."""
    channels: tuple[ChannelSnapshot, ...]


@dataclass(frozen=True)
class WatchingChanged(Event):
    """None означає, що ми перестали дивитись будь-що."""
    channel: ChannelSnapshot | None


@dataclass(frozen=True)
class StreamOffline(Event):
    channel_name: str


# ---- дропи

@dataclass(frozen=True)
class DropProgress(Event):
    drop_name: str
    game: str
    current_minutes: int
    required_minutes: int
    # Назва кампанії. «Гра» для подій — це категорія Twitch «Special Events», і
    # вона не відповідає на питання «за що ці дропи»: відповідає кампанія
    # («EWC 2026»). Людина 17.08, дивлячись на «EWC Platinum — Special
    # Events»: «і яка це гра?»
    campaign: str = ""


@dataclass(frozen=True)
class DropClaimed(Event):
    drop_name: str
    game: str
    rewards: str
    # для історії: за ними після перезапуску видно, що про це вже казали
    drop_id: str = ""
    account: int = 0


@dataclass(frozen=True)
class CampaignFinished(Event):
    campaign_name: str
    game: str
    campaign_id: str = ""
    account: int = 0


@dataclass(frozen=True)
class InventoryUpdated(Event):
    campaigns: tuple[CampaignSnapshot, ...]


@dataclass(frozen=True)
class CampaignAppeared(Event):
    """З'явилась нова кампанія для гри зі списку спостереження.

    Сенс саме в тому, щоб дізнатися **не перериваючи** поточний фарм: майнер
    тримається за свій вибір, а людина сама вирішує, чи перемикатись. Тому це
    подія-новина, а не команда.
    """

    campaigns: tuple[CampaignSnapshot, ...]


@dataclass(frozen=True)
class ProgressStalled(Event):
    """Кілька хвилин поспіль жоден із рівнів відліку не дав приросту.

    Прямо адресує баг, через який майнер тихо крутиться без результату.
    """
    minutes_without_progress: int
    channel_name: str
    # Кампанія, якій Twitch зараховує перегляд замість нашої. Порожньо — причина
    # невідома. Без цього поля повідомлення звинувачувало ручний перегляд навіть
    # тоді, коли ядро точно знало справжню причину.
    counted_elsewhere: str = ""


@dataclass(frozen=True)
class UpdateAvailable(Event):
    """Є новіша збірка. `files` — скільки файлів з іншим хешем треба скачати."""
    version: str
    files: int
    bytes_to_fetch: int


@dataclass(frozen=True)
class UpdateFailed(Event):
    reason: str


@dataclass(frozen=True)
class ProtocolStale(Event):
    """Twitch більше не знає наших persisted-запитів — змінились хеші.

    `PersistedQueryNotFound` сам по собі нормальний: це стан кешу, і приходить
    сплеском. Тут інше — запит не ожив і після повторної спроби, тобто хеш у
    `protocol.py` треба оновлювати руками. Без цієї події таке проявлялось би
    як безкінечні самоперезапуски ядра з невиразною причиною.

    `storm=True` — провалились усі перевірені запити разом; це радше глобальний
    скид кешу на боці Twitch, ніж зміна саме наших хешів.
    """

    operations: tuple[str, ...]
    storm: bool = False


@dataclass(frozen=True)
class WatchUncounted(Event):
    """Хвилина не вийшла з машини — ні через spade, ні через запасний GQL.

    Окремо від застою: той ловить «Twitch мовчить про прогрес», а це —
    «перегляд взагалі не доставили». Типова причина — блокувальник ріже
    `spade.twitch.tv`, а GraphQL при цьому живий, тож вікно показує
    «зв'язок є».
    """
    channel_name: str
    consecutive: int


@dataclass(frozen=True)
class DeadlineRisk(Event):
    """Кампанії, які вже не встигнути закрити до кінця їх вікна.

    Рахунок робився й раніше — `slack` менший за одиницю означає, що часу
    лишилось менше, ніж потрібно хвилин перегляду. Але бачив його лише
    сортувальник режиму TIGHTEST_FIT, а людина дізнавалась про програш аж тоді,
    коли кампанія тихо зникала з інвентаря.
    """
    campaigns: tuple[RiskSnapshot, ...]


@dataclass(frozen=True)
class WindowVisibility(Event):
    """Просимо інтерфейс сховати вікно в трей або дістати його назад.

    Ядро не викликає вікно напряму: воно про інтерфейс нічого не знає, і саме
    тому команда з Telegram доходить сюди подією, а не викликом методу GUI.
    """
    visible: bool


@dataclass(frozen=True)
class WebsocketStatus(Event):
    index: int
    status: str
    topics: int


# ---- знімки станів (щоб не тягнути живі об'єкти ядра в інтерфейси)

@dataclass(frozen=True)
class RiskSnapshot:
    """Кампанія під загрозою: скільки хвилин ще треба і скільки часу лишилось.

    `id` потрібен не інтерфейсу, а історії: за ним після перезапуску видно,
    про яку кампанію вже попереджали, і та сама новина не приходить удруге.
    """
    id: str
    name: str
    game: str
    minutes_needed: int
    minutes_available: int


@dataclass(frozen=True)
class ChannelSnapshot:
    id: int
    name: str
    game: str | None
    viewers: int
    online: bool
    drops_enabled: bool
    acl_based: bool
    # Заголовок трансляції. На турнірах категорія Twitch — «Special Events», і
    # з неї не видно, у що грають; гра названа саме в заголовку. Людина 17.08:
    # «не зрозуміло яка гра фармиться зараз».
    stream_title: str = ""
    idle: bool = False


@dataclass(frozen=True)
class DropSnapshot:
    id: str
    name: str
    current_minutes: int
    required_minutes: int
    claimed: bool
    can_claim: bool
    # адреса картинки нагороди; порожня, якщо Twitch її не дав
    image: str = ""


@dataclass(frozen=True)
class CampaignSnapshot:
    id: str
    name: str
    game: str
    active: bool
    upcoming: bool
    expired: bool
    ends_at: datetime
    claimed_drops: int
    total_drops: int
    drops: tuple[DropSnapshot, ...]
    # обкладинка гри
    image: str = ""
    # ⚠️ Чи прив'язаний ігровий акаунт. Без цього поля інтерфейс не міг
    # відрізнити «фармимо» від «ніколи не візьмемо»: 06.09 картка «Скоро
    # завершаться» показувала Albion Online і Black Desert нарівні з рештою,
    # хоч програма їх не чіпала — нуль намайнених хвилин із 345 таких дропів.
    # Людина побачила це як «фармить те, до чого акаунт не прив'язаний».
    linked: bool = True


@dataclass(frozen=True)
class AccountLinkLost(Event):
    """Кампанія, у якій уже є намайнені хвилини, більше не прив'язана.

    ⚠️ Скарга, що повторюється в усіх подібних програмах: Twitch показує
    «connect», хоч акаунт був прив'язаний; кнопка Claim нічого не робить;
    «кампанія відв'язалась через застарілу авторизацію». Найгірше тут те, що
    людина дізнається про це, **вже втративши години перегляду**.

    Ознака навмисно вузька — саме хвилини, які вже намайнено. Просто
    непривʼязаних кампаній у Twitch сотні (в одному живому інвентарі їх було
    345), і кричати про кожну означало б поховати новину в шумі. А от прогрес,
    який раптом став марним, стосується людини напевно.
    """

    campaigns: tuple[str, ...]
    minutes_lost: int


@dataclass(frozen=True)
class LinkHint:
    """Кампанія, яку варто було б відкрити прив'язкою акаунта."""

    name: str
    game: str
    url: str
    drops: int


@dataclass(frozen=True)
class TwinPaused(Event):
    """Програму запущено ще й на іншому комп'ютері; ця копія стала на паузу."""

    host: str
    # та копія — на комп'ютері, який людина позначила основним
    main: bool = False


@dataclass(frozen=True)
class TwinResumed(Event):
    """Інша копія закрилась або зникла — ця знову фармить."""

    host: str


@dataclass(frozen=True)
class TwinSuspected(Event):
    """Акаунтом користуються ще десь, а домовитись ні з ким.

    Це або стара версія програми, або людина дивиться Twitch сама. Тому лише
    кажемо: ставити паузу через те, що хтось відкрив стрім, було б гірше.
    """


@dataclass(frozen=True)
class AccountLinkNeeded(Event):
    """Дропи, до яких бракує лише прив'язки ігрового акаунта.

    ⚠️ Ознака навмисно ВУЗЬКА — лише ігри, які людина сама назвала в пріоритеті
    чи в списку спостереження. Непривʼязаних кампаній у Twitch сотні: у живому
    інвентарі їх було 345 у 81 грі, і майже всі — про ігри, у які людина не
    грає. Підказка «в лоб» стала б стіною тексту, яку гортають не читаючи, а
    отже й не помічають серед неї важливого.

    Відрізняється від `AccountLinkLost`: там прив'язка БУЛА і злетіла вже після
    того, як намайновано години. Тут її не було ніколи, і це не втрата, а
    пропущена можливість.
    """

    campaigns: tuple[LinkHint, ...]


# ================================================================ шина подій

Handler = Callable[[Event], Any | Awaitable[Any]]


class Router:
    """Таблиця «тип події → що з нею робити». Заміна ланцюжкам `isinstance`.

    ⚠️ Написано за реальною ціною. Показ подій жив у трьох незалежних
    ланцюжках `elif isinstance(event, …)`: вікно, журнал і Telegram. Нову подію
    треба було додати в три місця, і забути одне — тихо: код працює, лінтер
    чистий, тести зелені, просто людина ніколи не побачить те, про що програма
    хотіла сказати. Саме так вийшло з оновленням — подія була, у вікні
    показувалась, а бот про неї мовчав.

    Що дає таблиця, чого не давав ланцюжок:

    * маршрут оголошується поруч з обробником, а не десь у середині
      двадцятигілкової драбини;
    * `covered()` віддає множину охоплених типів, тож перевірка може спитати
      «а всі події оброблені?» — і ланцюжок такого питання не витримував;
    * порядок гілок перестає щось означати. У драбині `isinstance` підклас,
      записаний нижче за свій батьківський клас, не отримував керування ніколи,
      і помітити це можна було лише очима.

    Шукаємо ТОЧНИЙ тип, без успадкування: усі події — плоскі `dataclass`, а
    неявне підхоплення підкласів робить із таблиці ту саму драбину, тільки
    невидиму.
    """

    __slots__ = ("_groups", "_routes")

    def __init__(self) -> None:
        self._routes: dict[type, Callable[..., Any]] = {}
        self._groups: dict[type, str] = {}

    def on(self, *types: type, group: str = "") -> Callable[..., Any]:
        """Реєструє обробник на один або кілька типів подій.

        `group` — необов'язкова мітка на кшталт «важливе» чи «рутина»: споживач
        сам вирішує, чи показувати групу, і не мусить повторювати цю перевірку
        в кожному обробнику.
        """
        def register(handler: Callable[..., Any]) -> Callable[..., Any]:
            for kind in types:
                if kind in self._routes:
                    # Тиха підміна маршруту — це загублена подія, і знайти таке
                    # потім важко. Краще впасти тут, під час імпорту.
                    raise ValueError(
                        f"{kind.__name__} уже має обробник "
                        f"{self._routes[kind].__qualname__}"
                    )
                self._routes[kind] = handler
                if group:
                    self._groups[kind] = group
            return handler

        return register

    def dispatch(self, event: Event, *, owner: Any = None,
                 allow: Callable[[str], bool] | None = None) -> Any:
        """Віддає подію її обробникові. Немає маршруту — тихо `None`.

        Тиша тут навмисна: не кожен споживач показує все, і подія без маршруту
        це нормальний стан, а не помилка. Що жодну подію не забули показати
        ніде — стежить перевірка через `covered()`, і робить це раз, а не на
        кожній події в рантаймі.

        `owner` потрібен, коли обробники — методи класу: декоратор бачить їх
        незв'язаними функціями, тож отримувач передається сюди явно.
        """
        handler = self._routes.get(type(event))
        if handler is None:
            return None
        if allow is not None:
            group = self._groups.get(type(event), "")
            if group and not allow(group):
                return None
        return handler(event) if owner is None else handler(owner, event)

    def covered(self) -> frozenset[type]:
        """Типи подій, які цей маршрутизатор уміє показати."""
        return frozenset(self._routes)


class EventBus:
    """Проста шина «опублікував і забув».

    Свідоме рішення: помилка підписника ніколи не валить того, хто емітив. Якщо Telegram
    ліг, майнінг має продовжуватись — сповіщення це зручність, а не частина фарму.
    """

    def __init__(self) -> None:
        self._handlers: list[Handler] = []
        self._tasks: set[asyncio.Task[Any]] = set()

    def subscribe(self, handler: Handler) -> Callable[[], None]:
        """Підписує обробник. Повертає функцію відписки."""
        self._handlers.append(handler)

        def unsubscribe() -> None:
            if handler in self._handlers:
                self._handlers.remove(handler)

        return unsubscribe

    def emit(self, event: Event) -> None:
        for handler in list(self._handlers):
            try:
                result = handler(event)
            except Exception:
                logger.exception(
                    f"Підписник {getattr(handler, '__qualname__', handler)} впав "
                    f"на події {type(event).__name__}"
                )
                continue
            if inspect.isawaitable(result):
                self._spawn(result)

    def _spawn(self, coro: Awaitable[Any]) -> None:
        try:
            task = asyncio.ensure_future(coro)
        except RuntimeError:
            # немає активного циклу — емісія поза asyncio; просто ігноруємо асинхронну частину
            return
        self._tasks.add(task)
        task.add_done_callback(self._reap)

    def _reap(self, task: asyncio.Task[Any]) -> None:
        self._tasks.discard(task)
        if task.cancelled():
            return
        exc = task.exception()
        if exc is not None:
            logger.exception("Асинхронний підписник впав", exc_info=exc)

    async def drain(self) -> None:
        """Дочекатись поточних асинхронних обробників — потрібно при завершенні роботи."""
        if self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    # зручні скорочення, щоб не імпортувати класи подій усюди
    def status(self, text: str) -> None:
        self.emit(StatusChanged(text))

    def log(self, text: str) -> None:
        logger.info(text)
        self.emit(LogLine(text))


# ================================================================ шина команд

class CommandType(Enum):
    PAUSE = auto()
    RESUME = auto()
    RELOAD = auto()
    SCHEDULE_CHANGED = auto()
    IDLE_CHANGED = auto()
    # повний перезапуск процесу, на відміну від RELOAD (лише перечитати інвентар)
    REBOOT = auto()
    SWITCH = auto()
    # згорнути вікно в трей або дістати його назад
    SHOW_WINDOW = auto()
    HIDE_WINDOW = auto()
    PRIORITY_ADD = auto()
    PRIORITY_REMOVE = auto()
    EXCLUDE_ADD = auto()
    EXCLUDE_REMOVE = auto()
    SHUTDOWN = auto()
    APPLY_UPDATE = auto()


@dataclass(frozen=True)
class Command:
    type: CommandType
    argument: str = ""
    # куди відповісти про результат; заповнює відправник (напр. Telegram — своїм chat_id)
    reply_to: Any = None


# Команди, які стану ядра не змінюють, а лише переказуються інтерфейсу.
# Черга для них шкідлива: головний цикл забирає команди між стадіями, а стадія
# («Шукаю канали») триває до хвилини — і вікно розгортається аж по її кінці.
IMMEDIATE_COMMANDS = frozenset({CommandType.SHOW_WINDOW, CommandType.HIDE_WINDOW})


class ControlBus:
    """Черга команд ззовні до ядра.

    Черга, а не прямі виклики, — щоб команда з Telegram-потоку не змінювала стан майнера
    посеред ітерації головного циклу. Виняток — `IMMEDIATE_COMMANDS`: вони стану не
    чіпають, тож ідуть повз чергу й виконуються в момент надходження.
    """

    def __init__(self) -> None:
        self._queue: asyncio.Queue[Command] = asyncio.Queue()
        # Сигнал «є що забрати». Потрібен, щоб головний цикл прокидався на команду,
        # а не опитував чергу за таймером: опитування змушувало його щосекунди
        # переграти поточний стан і засмічувало інтерфейс повтореннями статусу.
        self._signal = asyncio.Event()
        self._immediate: Callable[[Command], None] | None = None

    def set_immediate_handler(self, handler: Callable[[Command], None]) -> None:
        """Ставить обробник, що виконує `IMMEDIATE_COMMANDS` не чекаючи циклу."""
        self._immediate = handler

    def send(self, command: Command) -> None:
        if command.type in IMMEDIATE_COMMANDS and self._immediate is not None:
            self._immediate(command)
            return
        self._queue.put_nowait(command)
        self._signal.set()

    def wait(self) -> Coroutine[Any, Any, bool]:
        """Чекає появи хоча б однієї команди."""
        return self._signal.wait()

    def get_nowait(self) -> Command | None:
        try:
            return self._queue.get_nowait()
        except asyncio.QueueEmpty:
            return None

    async def get(self) -> Command:
        return await self._queue.get()

    def drain_pending(self) -> list[Command]:
        """Забирає всі накопичені команди за раз — так їх обробляє головний цикл."""
        # Гасити сигнал треба ДО вигрібання: команда, що надійшла посеред нього,
        # інакше лишилась би в черзі з погашеним сигналом і чекала наступного
        # пробудження — а воно настає лише зі зміною стану, тобто хвилинами.
        self._signal.clear()
        commands: list[Command] = []
        while (command := self.get_nowait()) is not None:
            commands.append(command)
        return commands
