"""Налаштування користувача.

Аргументи командного рядка мають перевагу над файлом: разовий запуск можна
змінити, не чіпаючи збережену конфігурацію.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, TypedDict

from core.config import CONFIG_FILE, DEFAULT_IMAGE_SIZE, FarmMode
from core.toolbox import load_json, register_enum, save_json

if TYPE_CHECKING:
    from argparse import Namespace
    from pathlib import Path

register_enum(FarmMode)


class TelegramConfig(TypedDict):
    enabled: bool
    bot_token: str
    # білий список; усе, що прийшло не звідси, ігнорується
    chat_ids: list[int]
    notify_critical: bool
    notify_rewards: bool
    notify_routine: bool
    report_every_hours: int
    allow_control: bool
    # VERSION, коли востаннє ставили аватар. Порожньо — ще не ставили.
    photo_version: str


class ScheduleConfig(TypedDict):
    enabled: bool
    days: list[int]
    start: str
    end: str


class WebPanelConfig(TypedDict):
    enabled: bool
    lan: bool
    internet: bool
    port: int


class ConfigShape(TypedDict):
    farm_mode: FarmMode
    priority: list[str]
    exclude: list[str]
    # Ігри, про нові кампанії яких хочемо знати, навіть коли фармиться інше.
    # Порожньо — не сповіщати: програма мовчазна, поки її не попросили говорити.
    watch_games: list[str]
    dark_theme: bool
    start_in_tray: bool
    autostart: bool
    tray_notifications: bool
    farm_cosmetics: bool
    # Спершу ігрові предмети, а значки й емоції — коли предметів немає.
    items_first: bool
    verify_channel_drops: bool
    drop_images: bool
    check_updates: bool
    # Як забарвлювати смугу прогресу: "state" — кольором стану фарму
    # (зелена/червона/жовта), "rainbow" — переливається незалежно від стану.
    progress_style: str
    # Гірлянда й сніг у новорічні дні (`core/festive.py`).
    festive: bool
    # Не братися за кампанії, де жоден дроп уже не встигнути до їх кінця.
    skip_hopeless: bool
    # Вбудований набір кольорів. Порожньо — вбудована тема. Перекривається
    # файлом theme.json, якщо він є.
    theme_preset: str
    # Вести журнал у файл. Типово так: без нього скарга «щось не працює»
    # не має жодного сліду, і причину доводиться шукати запитами до Twitch.
    keep_log: bool
    # Куди складати журнал. Порожньо — «Документи\TwitchDropFarm».
    log_dir: str
    image_size: int
    inventory_view: str
    browser_path: str
    proxy: str
    # "uk" типово. "auto" — мова Windows, якщо вона в наборі.
    language: str
    telegram: TelegramConfig
    discord_webhook: str
    hint_links: bool
    # Основний комп'ютер: поки він у мережі, друга копія програми чекає.
    primary_pc: bool
    farm_schedule: ScheduleConfig
    idle_enabled: bool
    idle_channels: list[str]
    web_panel: WebPanelConfig


DEFAULT_TELEGRAM: TelegramConfig = {
    "enabled": False,
    "bot_token": "",
    "chat_ids": [],
    "notify_critical": True,
    "notify_rewards": True,
    # рутина вимкнена: інакше це десятки повідомлень на день
    "notify_routine": False,
    "report_every_hours": 6,
    "allow_control": True,
    "photo_version": "",
}

DEFAULTS: ConfigShape = {
    # Не PRIORITY_LIST: при порожньому списку той режим означає «не фармити
    # нічого», і свіжовстановлена програма мовчки простоює. Стандартна
    # поведінка має бути корисною.
    "farm_mode": FarmMode.SOONEST_END,
    "priority": [],
    "exclude": [],
    "watch_games": [],
    "dark_theme": True,
    "start_in_tray": False,
    # ⚠️ Намір людини, а не стан реєстру. Стан читається з реєстру, але коли
    # запис звідти зникає — а він зникає, антивірус має право прибрати
    # автозавантаження після заміни бінарника — програма мусить знати, що
    # автозапуск ХОТІЛИ, і повернути його. Без цього поля втрата виглядала
    # як «після оновлення автозапуск не проходить, вмикай руками».
    "autostart": False,
    "tray_notifications": True,
    "farm_cosmetics": False,
    "items_first": True,
    "verify_channel_drops": False,
    # Типово вимкнено: програма мовчазна за задумом, і ходити в мережу заради
    # картинок має лише тоді, коли про це попросили.
    "drop_images": False,
    # Раз на запуск питати GitHub, чи є новіші файли (за SHA-256).
    "check_updates": True,
    # Типово переливчаста — за словом людини. Колір за станом лишається
    # доступним вимикачем: він несе зміст (іде / стоїть / не зараховується),
    # і кому важливіший зміст за красу, вимикає перелив однією галочкою.
    "progress_style": "rainbow",
    "festive": True,
    # Типово вимкнено: програма не має мовчки звужувати те, що фармить. Хто
    # хоче не витрачати години на безнадійне — вмикає свідомо.
    "skip_hopeless": False,
    "theme_preset": "",
    "keep_log": True,
    "log_dir": "",
    # Розмір картинки в списку. Кеш на диску завжди більший, тож це число
    # можна міняти будь-коли — качати наново нічого не доведеться.
    "image_size": DEFAULT_IMAGE_SIZE,
    # "list" або "tiles". Список щільний і показує все відразу; плитки
    # показують саме нагороду — заради них картинки й завантажуються.
    "inventory_view": "list",
    "browser_path": "",
    "proxy": "",
    "language": "uk",
    "telegram": DEFAULT_TELEGRAM,
    # Адреса вебхука Discord. Порожньо — канал вимкнений; це не токен бота й
    # доступу до листування не дає, але й показувати її стороннім не варто:
    # хто має адресу, той може писати в канал.
    "discord_webhook": "",
    # Підказувати про кампанії, до яких бракує прив'язки акаунта. Лише для
    # ігор зі списку пріоритету чи спостереження — і все одно вимикається,
    # бо комусь ці нагадування ні до чого.
    "hint_links": True,
    "primary_pc": False,
    "farm_schedule": {"enabled": False, "days": list(range(7)),
                      "start": "08:00", "end": "23:00"},
    "idle_enabled": False,
    "idle_channels": [],
    "web_panel": {"enabled": False, "lan": False, "internet": False, "port": 8765},
}


class Settings:
    """Доступ до налаштувань як до атрибутів, зі збереженням на диск."""

    _INTERNAL = frozenset({"_stored", "_args", "_dirty", "_broken"})

    def __init__(self, args: Namespace | None = None):
        broken: list[Path] = []
        object.__setattr__(self, "_stored", load_json(
            CONFIG_FILE, DEFAULTS, path_keys=("browser_path", "log_dir"),
            on_broken=broken.append,
        ))
        object.__setattr__(self, "_broken", broken)
        object.__setattr__(self, "_args", args)
        object.__setattr__(self, "_dirty", False)

    def __getattr__(self, name: str) -> Any:
        args = object.__getattribute__(self, "_args")
        if args is not None and hasattr(args, name):
            return getattr(args, name)
        stored = object.__getattribute__(self, "_stored")
        if name in stored:
            return stored[name]
        raise AttributeError(f"Немає налаштування «{name}»")

    def __setattr__(self, name: str, value: Any) -> None:
        if name in self._INTERNAL:
            object.__setattr__(self, name, value)
            return
        stored = object.__getattribute__(self, "_stored")
        if name not in stored:
            raise AttributeError(f"Немає налаштування «{name}»")
        if stored[name] != value:
            stored[name] = value
            object.__setattr__(self, "_dirty", True)

    def take_broken(self) -> Path | None:
        """Копія зламаного settings.json — один раз, щоб сказати людині."""
        return self._broken.pop() if self._broken else None

    def touch(self) -> None:
        """Позначити зміненим — для вкладених структур на кшталт telegram."""
        object.__setattr__(self, "_dirty", True)

    def save(self, *, force: bool = False) -> None:
        if self._dirty or force:
            save_json(CONFIG_FILE, self._stored)
            object.__setattr__(self, "_dirty", False)

    @property
    def telegram_config(self) -> TelegramConfig:
        return self._stored["telegram"]
