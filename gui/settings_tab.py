"""Вкладка «Налаштування»: розділи ліворуч, рядки праворуч.

Раніше це була одна довга стрічка у дві колонки, де перемикач теми стояв між
журналом і картинками. Тепер кожен розділ — про одне, і в ньому все на видноті.
Зміни діють одразу, кнопки «Зберегти» немає навмисно.
"""
from __future__ import annotations

import tkinter as tk
from typing import TYPE_CHECKING

import customtkinter as ctk
from PIL import Image, ImageDraw

from core import autostart
from core.config import MAX_IMAGE_SIZE, MIN_IMAGE_SIZE, documents_dir
from core.config import FarmMode as PriorityMode
from core.i18n import LANGS, NAMES, t
from gui.choice import Choice
from gui.idle_panel import IdlePanel
from gui.schedule_panel import SchedulePanel
from gui.theme import PRESETS, preset
from gui.web_panel_controls import WebPanelControls
from gui.widgets import PAD

if TYPE_CHECKING:
    from gui.app import GUI
    from gui.choice import Pages

SECTIONS = ("farm", "games", "schedule", "alerts", "look", "pc", "about")


def swatch(page: str, card: str, accent: str, *, size: int = 22) -> Image.Image:
    """Зразок теми: кружечок, де видно і тло, і картку, і акцент."""
    big = size * 4
    picture = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    draw = ImageDraw.Draw(picture)
    draw.ellipse((0, 0, big - 1, big - 1), fill=page, outline=accent, width=6)
    inner = (big * .2, big * .2, big * .8, big * .8)
    draw.ellipse(inner, fill=card)
    draw.pieslice(inner, 90, 270, fill=accent)
    return picture


class SettingsTab:
    """Вкладка налаштувань, яка володіє власними віджетами та змінними стану."""

    autostart_var: tk.BooleanVar
    badges_var: tk.BooleanVar
    block_entry: ctk.CTkEntry
    block_list: tk.Listbox
    boot_var: tk.BooleanVar
    dark_var: tk.BooleanVar
    festive_var: tk.BooleanVar
    discord_entry: ctk.CTkEntry
    hints_var: tk.BooleanVar
    hopeless_var: tk.BooleanVar
    images_var: tk.BooleanVar
    items_var: tk.BooleanVar
    keeplog_var: tk.BooleanVar
    lang_var: tk.StringVar
    logdir_var: tk.StringVar
    mode_var: tk.StringVar
    preset_var: tk.StringVar
    primary_var: tk.BooleanVar
    prio_entry: ctk.CTkEntry
    prio_list: tk.Listbox
    rainbow_var: tk.BooleanVar
    section_var: tk.StringVar
    size_label: ctk.CTkLabel
    size_var: tk.IntVar
    tg_hint: ctk.CTkLabel
    tg_var: tk.BooleanVar
    updates_var: tk.BooleanVar
    watch_entry: ctk.CTkEntry
    watch_list: tk.Listbox

    def __init__(self, gui: GUI, tabs: Pages) -> None:
        self.gui = gui
        self.settings = gui._twitch.settings
        page = tabs.add(t("tab_settings"))

        self.section_var = tk.StringVar(value=SECTIONS[0])
        menu = Choice(gui, page, [(name, t(f"set_{name}")) for name in SECTIONS],
                      self.section_var, self._show_section, quiet=True, columns=1,
                      height=38, gap=2)
        menu.pack(side="left", fill="y", padx=(0, 24))
        # ⚠️ Прокрутка обов'язкова: програма живе в треї й часто відкривається
        # невеликою, і без неї нижні рядки просто обрізались.
        self.body = gui._paint(
            ctk.CTkScrollableFrame(page, corner_radius=0),
            fg_color="page", scrollbar_button_color="line",
            scrollbar_button_hover_color="muted", scrollbar_fg_color="page")
        self.body.pack(side="left", fill="both", expand=True)
        self.body._parent_canvas.configure(yscrollcommand=self._scrolled)

        self.sections: dict[str, ctk.CTkFrame] = {
            name: ctk.CTkFrame(self.body, fg_color="transparent") for name in SECTIONS}
        self._build_farm(self.sections["farm"])
        self._build_games(self.sections["games"])
        self.schedule_panel = SchedulePanel(gui, self.sections["schedule"])
        self.idle_panel = IdlePanel(gui, self.sections["schedule"])
        self._build_alerts(self.sections["alerts"])
        self._build_look(self.sections["look"])
        self._build_pc(self.sections["pc"])
        about = gui._setting(self.sections["about"], t("about_title"))
        gui._button(about, t("about_open"), gui._open_about).grid(
            row=0, column=1, padx=(0, PAD))
        self._show_section()

    def _show_section(self) -> None:
        for frame in self.sections.values():
            frame.pack_forget()
        self.sections[self.section_var.get()].pack(fill="both", expand=True, padx=(0, 10))
        self.body._parent_canvas.yview_moveto(0)

    def _scrolled(self, first: str, last: str) -> None:
        """Смуга прокрутки лише там, де є що прокручувати."""
        bar = self.body._scrollbar
        bar.set(float(first), float(last))
        if float(first) <= 0 and float(last) >= 1:
            bar.grid_remove()
        else:
            bar.grid()

    # ------------------------------------------------------------ розділи

    def _build_farm(self, page: ctk.CTkFrame) -> None:
        gui, settings = self.gui, self.settings
        gui._text(page, t("farm_mode"), size=16, strong=True).pack(anchor="w", pady=(0, 10))
        self.mode_var = tk.StringVar(value=settings.farm_mode.name)
        Choice(gui, page, (
            (PriorityMode.SOONEST_END.name, t("mode_soonest")),
            (PriorityMode.TIGHTEST_FIT.name, t("mode_tightest")),
            (PriorityMode.LINKED_ONLY.name, t("mode_linked")),
            (PriorityMode.PRIORITY_LIST.name, t("mode_priority")),
        ), self.mode_var, gui._mode_changed, columns=2, height=48, gap=8).pack(
            fill="x", pady=(0, PAD))
        self.items_var = tk.BooleanVar(value=settings.items_first)
        gui._switch_row(page, t("items_first"), self.items_var, gui._misc_changed,
                        t("items_first_hint"))
        self.badges_var = tk.BooleanVar(value=settings.farm_cosmetics)
        gui._switch_row(page, t("farm_cosmetics"), self.badges_var, gui._misc_changed,
                        t("farm_cosmetics_hint"))
        self.hopeless_var = tk.BooleanVar(value=settings.skip_hopeless)
        gui._switch_row(page, t("skip_hopeless"), self.hopeless_var, gui._misc_changed,
                        t("skip_hopeless_hint"))
        self.hints_var = tk.BooleanVar(value=settings.hint_links)
        gui._switch_row(page, t("hint_links"), self.hints_var, gui._misc_changed,
                        t("hint_links_hint"))

    def _build_games(self, page: ctk.CTkFrame) -> None:
        """Три списки поруч: що перше, про що казати, чого не чіпати."""
        gui, settings = self.gui, self.settings

        def column(index: int, title: str, hint: str) -> ctk.CTkFrame:
            card = gui._panel(page)
            card.grid(row=0, column=index, sticky="nsew", padx=(12 if index else 0, 0))
            page.grid_columnconfigure(index, weight=1, uniform="games")
            inner = ctk.CTkFrame(card, fg_color="transparent")
            inner.pack(fill="both", expand=True, padx=14, pady=14)
            # Список унизу, пояснення вгорі: різна довжина тексту не зсуває
            # списки один відносно одного.
            box = ctk.CTkFrame(inner, fg_color="transparent")
            box.pack(side="bottom", fill="x", pady=(10, 0))
            gui._text(inner, title, strong=True).pack(anchor="w")
            gui._hint(inner, hint, wrap=210).pack(anchor="w", pady=(4, 0))
            return box

        box = column(0, t("priority"), t("priority_hint"))
        self.prio_list = gui._listbox(box, settings.priority)
        self.prio_list.pack(fill="x")
        self.prio_entry = gui._list_row(box, gui._priority_add, gui._priority_remove)
        # Спостереження — окремо від пріоритету: пріоритет міняє, що фармити
        # зараз, а це лише новини про нові кампанії. Можна хотіти знати про
        # Rocket League, не перериваючи фарм WoT.
        box = column(1, t("watch_games"), t("watch_hint"))
        self.watch_list = gui._listbox(box, settings.watch_games)
        self.watch_list.pack(fill="x")
        self.watch_entry = gui._list_row(box, gui._watch_add, gui._watch_remove)
        box = column(2, t("blocked"), t("blocked_hint"))
        self.block_list = gui._listbox(box, settings.exclude)
        self.block_list.pack(fill="x")
        self.block_entry = gui._list_row(box, gui._block_add, gui._block_remove)

    def _build_alerts(self, page: ctk.CTkFrame) -> None:
        gui, settings = self.gui, self.settings
        box = gui._block(page, t("telegram"))
        self.tg_var = tk.BooleanVar(value=settings.telegram["enabled"])
        gui._switch(box, t("telegram_on"), self.tg_var, gui._telegram_changed).pack(anchor="w")
        self.tg_hint = gui._hint(box, gui._telegram_hint(), wrap=560)
        self.tg_hint.pack(anchor="w", pady=(8, 10))
        gui._button(box, t("connect_bot"), gui._open_telegram_setup).pack(anchor="w")

        box = gui._block(page, t("discord"), top=12)
        gui._hint(box, t("discord_hint"), wrap=560).pack(anchor="w")
        self.discord_entry = gui._entry(box, placeholder=t("discord_url"))
        self.discord_entry.pack(fill="x", pady=(10, 0))
        # Порожній рядок стер би підказку, тож вставляємо лише справжню адресу.
        if settings.discord_webhook:
            self.discord_entry.insert(0, settings.discord_webhook)
        self.discord_entry.bind("<FocusOut>", gui._discord_changed)
        self.discord_entry.bind("<Return>", gui._discord_changed)

    def _build_look(self, page: ctk.CTkFrame) -> None:
        gui, settings = self.gui, self.settings
        self.dark_var = tk.BooleanVar(value=settings.dark_theme)
        gui._switch_row(page, t("dark_theme"), self.dark_var, gui._misc_changed)

        box = gui._block(page, t("theme_colours"))
        labels = {name: t(f"theme_{name or 'builtin'}") for name in PRESETS}
        self.preset_var = tk.StringVar(
            value=labels.get(settings.theme_preset, labels[""]))
        picker = Choice(gui, box, [(label, label) for label in labels.values()],
                        self.preset_var, gui._preset_changed, columns=4, height=42, gap=8)
        for name, label in labels.items():
            colours = {**gui.builtin_dark(), **preset(name)}
            picker.buttons[label].configure(image=ctk.CTkImage(
                swatch(colours["page"], colours["card"], colours["accent"]), size=(22, 22)))
        picker.pack(fill="x")
        gui._button(box, t("theme_export"), gui._export_theme).pack(anchor="w", pady=(12, 0))
        ctk.CTkFrame(page, fg_color="transparent", height=12).pack()

        self.rainbow_var = tk.BooleanVar(value=settings.progress_style == "rainbow")
        gui._switch_row(page, t("progress_rainbow"), self.rainbow_var, gui._misc_changed,
                        t("progress_rainbow_hint"))
        self.festive_var = tk.BooleanVar(value=settings.festive)
        gui._switch_row(page, t("festive"), self.festive_var, gui._misc_changed,
                        t("festive_hint"))
        self.images_var = tk.BooleanVar(value=settings.drop_images)
        gui._switch_row(page, t("drop_images"), self.images_var, gui._misc_changed,
                        t("image_cache_hint"))
        card = gui._setting(page, t("image_size_label").rstrip(":： "))
        side = ctk.CTkFrame(card, fg_color="transparent")
        side.grid(row=0, column=1, padx=(0, PAD))
        self.size_var = tk.IntVar(value=gui._image_size)
        gui._paint(
            ctk.CTkSlider(
                side, from_=MIN_IMAGE_SIZE, to=MAX_IMAGE_SIZE, variable=self.size_var,
                command=gui._image_size_changed, width=200, height=18,
            ),
            fg_color="line", progress_color="accent", button_color="accent",
            button_hover_color="fg",
        ).pack(side="left", padx=(0, 12))
        self.size_label = gui._text(side, f"{gui._image_size} px", colour="muted")
        self.size_label.pack(side="left")

        stored = settings.language or "uk"
        self.lang_var = tk.StringVar(
            value=t("language_auto") if stored == "auto"
            else NAMES.get(stored, NAMES["uk"]))
        card = gui._setting(page, t("language"))
        gui._menu(card, [t("language_auto"), *[NAMES[code] for code in LANGS]],
                  self.lang_var, gui._language_changed).grid(row=0, column=1, padx=(0, PAD))

    def _build_pc(self, page: ctk.CTkFrame) -> None:
        gui, settings = self.gui, self.settings
        self.primary_var = tk.BooleanVar(value=settings.primary_pc)
        gui._switch_row(page, t("primary_pc"), self.primary_var, gui._misc_changed,
                        t("primary_pc_hint"))
        # Стан читаємо з реєстру, а не з налаштувань: запис могли зняти ззовні —
        # диспетчером завдань, чистилкою автозавантаження чи іншою збіркою.
        # Поза Windows галочку ховаємо: systemd/LaunchAgent — у docs/.
        self.boot_var = tk.BooleanVar(value=autostart.is_enabled())
        if autostart.is_supported():
            gui._switch_row(page, t("autostart"), self.boot_var, gui._autostart_changed)
        self.autostart_var = tk.BooleanVar(value=settings.start_in_tray)
        gui._switch_row(page, t("start_tray"), self.autostart_var, gui._misc_changed)
        self.updates_var = tk.BooleanVar(value=settings.check_updates)
        gui._switch_row(page, t("check_updates"), self.updates_var, gui._misc_changed)

        self.keeplog_var = tk.BooleanVar(value=settings.keep_log)
        gui._switch_row(page, t("keep_log"), self.keeplog_var, gui._misc_changed,
                        t("log_hint"))
        self.logdir_var = tk.StringVar(value=settings.log_dir)
        row = ctk.CTkFrame(page, fg_color="transparent")
        row.pack(fill="x", pady=(0, PAD))
        gui._button(row, t("log_open"), gui._open_log_dir).pack(side="right", padx=(8, 0))
        folder = gui._entry(row, self.logdir_var, placeholder=str(documents_dir()))
        folder.pack(side="left", fill="x", expand=True)
        # Шлях зберігається разом з рештою, але сам про зміну не скаже: без
        # цього він доживав до диска лише після клацання сусідньої галочки.
        folder.bind("<FocusOut>", lambda _event: self._log_dir_changed())
        folder.bind("<Return>", lambda _event: self._log_dir_changed())

        self.web_panel_controls = (WebPanelControls(gui, page, gui.web_panel)
                                   if gui.web_panel is not None else None)

    def _log_dir_changed(self) -> None:
        if self.logdir_var.get().strip() != self.settings.log_dir:
            self.gui._misc_changed()
