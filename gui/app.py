"""Tkinter-інтерфейс: ttk для таблиць, CustomTkinter для вкладки «Майнінг».

Чому два набори віджетів. Заокруглень, тумблерів і пристойного скролбара ttk
не вміє взагалі, і саме через це вікно виглядало старим. CustomTkinter це дає,
але не має аналога `Treeview` — а на ньому стоять «Канали» й «Інвентар». Тому
межа проведена там, де вона дешева: екран без таблиць переїхав, екрани з
таблицями лишились на ttk. Обидва набори — це той самий tkinter, тож живуть в
одному вікні без прошарків.

Картинки нагород показуються, лише коли їх увімкнули в налаштуваннях, і
беруться з кешу на диску — сам інтерфейс у мережу не ходить.

Інтеграція з asyncio: замість `root.mainloop()` крутимо `root.update()` з
asyncio-таски. Так усе лишається однопотоковим, і не потрібні ні
`call_soon_threadsafe`, ні блокування між потоками.
"""
from __future__ import annotations

import asyncio
import logging
import platform
import tkinter as tk
import webbrowser
from time import monotonic
from tkinter import messagebox, ttk
from typing import TYPE_CHECKING, Any

import customtkinter as ctk

from core import autostart
from core.config import (
    GITHUB_REPO,
    THEME_FILE,
    clamp_image_size,
)
from core.config import VERSION as __version__
from core.config import FarmMode as PriorityMode
from core.config import log_path as log_file
from core.events import (
    AccountLinkLost,
    AccountLinkNeeded,
    CampaignAppeared,
    ChannelsUpdated,
    Command,
    CommandType,
    ConnectionLost,
    ConnectionRestored,
    DropClaimed,
    DropProgress,
    Event,
    InventoryUpdated,
    LoggedIn,
    LoginRequired,
    LogLine,
    ProgressStalled,
    ProtocolStale,
    Router,
    StatusChanged,
    TwinPaused,
    TwinResumed,
    TwinSuspected,
    UpdateAvailable,
    UpdateFailed,
    WatchingChanged,
    WatchUncounted,
    WebsocketStatus,
    WindowVisibility,
)
from core.i18n import NAMES, t
from core.toolbox import human_size, plural
from gui.components.side_column import PAD, SideColumnMixin
from gui.progress import ProgressMixin
from gui.pulse import PulseDot
from gui.tabs.channels import ChannelsTabMixin
from gui.tabs.inventory import InventoryTabMixin
from gui.tabs.inventory import rounded_points as rounded_points
from gui.tabs.mining import MiningTabMixin
from gui.theme import PRESETS, blended, preset, read_overrides
from gui.theme import export as export_theme
from gui.widgets import WidgetsMixin

if TYPE_CHECKING:
    from core.client import MinerClient as Twitch
    from core.web_panel import WebPanel
    from gui.settings_tab import SettingsTab

logger = logging.getLogger("TwitchDrops")

WINDOW_TITLE = f"Twitch Drop Farm v{__version__}"


# Індикатор у шапці: чи фарм насправді крутиться, а не лише «Дивимось».
FARM_BADGE = {
    "going": ("farm_going", "ok"),
    "stalled": ("farm_stalled", "err"),
    "uncounted": ("farm_uncounted", "err"),
    "paused": ("farm_paused", "warn"),
    "idle": ("farm_idle", "fg"),
}
# як часто прокручуємо цикл Tk; 20 к/с — непомітно для ока й дешево для CPU
TK_TICK = 0.05

DARK = {
    "bg": "#1b1b1f", "fg": "#e6e6e6", "alt": "#26262c", "muted": "#9a9aa3",
    "accent": "#9147ff", "ok": "#33cc66", "warn": "#ffb020", "err": "#ff5c5c",
}
LIGHT = {
    "bg": "#f5f5f7", "fg": "#1b1b1f", "alt": "#ffffff", "muted": "#6b6b73",
    "accent": "#772ce8", "ok": "#1a9e4b", "warn": "#b06a00", "err": "#c62828",
}

# Додаткові тони для вкладки «Майнінг»: картка мусить відрізнятись від тла, а в
# ttk-палітрі для цього не було чого взяти — `alt` там зайнятий полями вводу.
# `line` — межа картки замість рамки: тонка світліша смуга читається спокійніше
# за намальований бордюр, а тіней Tk не вміє взагалі.
CARD_DARK = {"page": "#141317", "card": "#1e1d24", "line": "#2a2933",
             "hover": "#3a2a63"}
CARD_LIGHT = {"page": "#eceaf0", "card": "#ffffff", "line": "#dcdae2",
              "hover": "#e6ddff"}

# Маршрути «подія → що показати у вікні». Оголошено до класу, бо декоратори в
# тілі класу виконуються під час його створення.
SHOW = Router()


class GUI(
    WidgetsMixin,
    ProgressMixin,
    SideColumnMixin,
    MiningTabMixin,
    ChannelsTabMixin,
    InventoryTabMixin,
):
    settings_tab: SettingsTab
    channel_var: tk.StringVar
    title_var: tk.StringVar
    title_label: ctk.CTkLabel
    drop_var: tk.StringVar
    progress: ctk.CTkProgressBar
    pause_btn: ctk.CTkButton
    log: tk.Text
    channel_tree: ttk.Treeview
    soon_rows: ctk.CTkFrame
    ending_rows: ctk.CTkFrame
    view_var: tk.StringVar
    tiles_note: ttk.Label
    inv_body: ttk.Frame
    inv_list: ttk.Frame
    inv_tree: ttk.Treeview
    inv_tiles: ctk.CTkFrame
    tiles_canvas: tk.Canvas
    tiles_holder: tk.Frame
    _tiles_columns: int

    def __init__(self, twitch: Twitch, *, web_panel: WebPanel | None = None):
        self.web_panel = web_panel
        self._twitch = twitch
        self._closed = asyncio.Event()
        self._poll_task: asyncio.Task[None] | None = None
        dark = twitch.settings.dark_theme
        self._load_palette(dark)

        from core.toolbox import enable_windows_dpi
        enable_windows_dpi()

        # CustomTkinter має власне поняття теми й масштабу. Масштаб вимикаємо
        # свідомо: DPI ми вже підняли самі (`enable_windows_dpi`), і другий
        # множник поверх нього роздував вікно на екранах зі 150 %.
        ctk.set_appearance_mode("dark" if dark else "light")
        ctk.deactivate_automatic_dpi_awareness()

        self.root = tk.Tk()
        self.root.title(WINDOW_TITLE)
        self.root.geometry("900x620")
        self.root.minsize(760, 520)
        self._apply_ui_fonts()
        # чи є куди ховатись; уточнюється, коли трей реально піднявся
        self._tray_available = False
        # питання про оновлення чекає, поки вікно намальоване й видиме
        self._pending_update: str | None = None
        self._ui_ready = False
        self._asking_update = False
        # стан кожного вебсокета окремо: індекс -> (статус, кількість топіків)
        self._ws_state: dict[int, tuple[str, int]] = {}
        self._images: dict[tuple[str, int], Any] = {}
        # CTk-віджети та ключі палітри, якими їх пофарбували: `_restyle_widgets`
        # проганяє список заново, коли міняється тема
        self._painted: list[tuple[Any, dict[str, str]]] = []
        self._last_inventory: InventoryUpdated | None = None
        # дропи, які просуваються просто зараз: назва -> (коли, гра, є, треба).
        # Турнірний канал роздає кілька кампаній одночасно, і Twitch зараховує
        # їх усі — тому показуємо всі, а не той, чий прогрес прийшов останнім.
        self._growing: dict[str, tuple[float, str, int, int]] = {}
        self._watching_name = ""
        self._farm_state = ""
        # Смуга прогресу їде до цілі плавно, а не стрибає: показане значення й
        # бажане живуть окремо, а `after` посуває перше до другого.
        self._progress_shown = 0.0
        self._progress_target = 0.0
        self._progress_job: str | None = None
        # Переливчаста смуга: окремий цикл, який крутиться лише коли її обрали.
        self._rainbow_phase = 0.0
        self._rainbow_job: str | None = None
        self.root.protocol("WM_DELETE_WINDOW", self.on_window_x)
        self._set_window_icon()
        self._apply_theme()

        self._build_layout()
        twitch.events.subscribe(self._on_event)

    def _load_palette(self, dark: bool) -> None:
        """Вбудована палітра плюс `theme.json`, якщо людина його поклала.

        Читаємо щоразу, а не один раз при старті: так виправлену тему видно
        після перемикання темної/світлої, без перезапуску програми.
        """
        base = DARK if dark else LIGHT
        cards = CARD_DARK if dark else CARD_LIGHT
        allowed = frozenset(base) | frozenset(cards)
        # Порядок навмисний: вбудована тема → обраний набір → theme.json.
        # Файл останній, бо це ручна правка: людина, яка його написала, має
        # бачити свій колір, а не колір набору.
        chosen = preset(self._twitch.settings.theme_preset)
        custom = {**chosen, **read_overrides(THEME_FILE, allowed)}
        self.palette = blended(base, custom)
        self.cards = blended(cards, custom)

    def _set_window_icon(self) -> None:
        """Значок у заголовку й на панелі завдань.

        Малюємо той самий, що в треї, — інакше програма мала б два різні
        обличчя. Посилання доводиться тримати в атрибуті: Tk його не зберігає,
        і без цього збирач сміття забере картинку разом із значком.
        """
        try:
            from PIL import ImageTk

            from gui.icon import make_icon
            self._icon_image = ImageTk.PhotoImage(make_icon(64))
            # стаби tkinter не знають про `ImageTk.PhotoImage` від Pillow, хоч
            # саме його `iconphoto` і приймає
            self.root.iconphoto(True, self._icon_image)  # type: ignore[arg-type]
        except Exception as error:
            # без значка програма працює так само — падати тут нема за що
            logger.debug(f"Значок вікна не встановлено: {error}")

    @property
    def _image_size(self) -> int:
        return clamp_image_size(self._twitch.settings.image_size)

    def _apply_ui_fonts(self) -> None:
        """Один шрифт на ttk і tk.Label — інакше шапка виглядає розмитішою за вкладки."""
        import tkinter.font as tkfont
        for name, size in (
            ("TkDefaultFont", 10),
            ("TkTextFont", 10),
            ("TkHeadingFont", 10),
            ("TkMenuFont", 10),
        ):
            try:
                tkfont.nametofont(name).configure(family="Segoe UI", size=size)
            except tk.TclError:
                pass

    # ------------------------------------------------------------ оформлення

    def _apply_theme(self) -> None:
        p = self.palette
        self.root.configure(bg=p["bg"])
        style = ttk.Style(self.root)
        with_theme = "clam" if "clam" in style.theme_names() else style.theme_use()
        style.theme_use(with_theme)
        style.configure(".", background=p["bg"], foreground=p["fg"],
                        fieldbackground=p["alt"], borderwidth=0)
        style.configure("TFrame", background=p["bg"])
        style.configure("TLabel", background=p["bg"], foreground=p["fg"])
        style.configure("TLabelframe", background=p["bg"], foreground=p["fg"])
        style.configure("TLabelframe.Label", background=p["bg"], foreground=p["fg"])
        style.configure("TButton", background=p["alt"], foreground=p["fg"], padding=6)
        style.map("TButton",
                  background=[("active", p["accent"]), ("pressed", p["accent"])],
                  foreground=[("active", "#ffffff"), ("pressed", "#ffffff")])
        style.configure("TRadiobutton", background=p["bg"], foreground=p["fg"])
        style.configure("TCombobox", fieldbackground=p["alt"], background=p["alt"],
                        foreground=p["fg"], arrowcolor=p["fg"])
        style.map("TCombobox",
                  fieldbackground=[("readonly", p["alt"])],
                  foreground=[("readonly", p["fg"])],
                  background=[("readonly", p["alt"])])
        # `TScrollbar`, `Horizontal.TScale`, `TCheckbutton` і `Accent.TButton`
        # звідси прибрані: віджетів, які вони фарбували, у проєкті вже немає
        # жодного. Мертвий стиль гірший за відсутній — його бачать при читанні
        # й вирішують, що місце десь оформлене, хоч насправді ні.
        self._style_tables(style)
        style.configure("TProgressbar", background=p["accent"], troughcolor=p["alt"],
                        thickness=8)
        self._restyle_widgets()

    # Наскільки рядок таблиці вищий за свій вміст. Щільні рядки видають вік
    # інтерфейсу сильніше за форму: у сучасних списках між рядками є повітря.
    ROW_PADDING = 14
    # Висота рядка без картинок. Було 24 — рівно висота тексту, тобто впритул.
    ROW_PLAIN = 32

    def _style_tables(self, style: ttk.Style) -> None:
        """Оформлення обох `Treeview`. Віджет лишається ttk — і це навмисно.

        На 198 каналах (`MAX_CHANNELS`) CustomTkinter дає 3026 мс на побудову
        списку проти 53 мс і 74 мс на оновлення однієї цифри глядачів проти
        7 мс, тримаючи 990 віджетів замість одного. Вікно крутиться в тому
        самому потоці, що й asyncio, тож це була б затримка не малювання, а
        самого фарму. Тому таблиці причісуємо стилем, а не переписуємо.

        Лишається чесний залишок: рядки прямокутні, і заокруглити їх у Tk
        неможливо. Зменшуємо контраст із рештою вікна, а не ховаємо це.
        """
        p, c = self.palette, self.cards
        # рядок трохи вищий за картинку, інакше вона обрізається зверху й знизу
        row = (self._image_size + self.ROW_PADDING
               if self._twitch.settings.drop_images else self.ROW_PLAIN)
        # Розкладки, а не кольори. Рамку поля й «підняття» заголовка малює сам
        # елемент розкладки, тож ні `borderwidth`, ні `relief` їх не прибирають:
        # по краю таблиці лишалась сіра канавка, а заголовки виглядали
        # натиснутими кнопками з дев'яностих. Прибираємо самі елементи.
        # Тип розкладки рекурсивний (елемент може мати `children` з такого ж
        # списку), і в стабах tkinter він не виражений — звідси `Any`.
        layouts: dict[str, list[tuple[str, Any]]] = {
            "Table.Treeview": [("Treeview.treearea", {"sticky": "nswe"})],
            # `cell` лишаємо — саме він малює тло заголовка; викидаємо `border`
            "Table.Treeview.Heading": [
                ("Treeheading.cell", {"sticky": "nswe"}),
                ("Treeheading.padding", {"sticky": "nswe", "children": [
                    ("Treeheading.text", {"sticky": "we"}),
                ]}),
            ],
        }
        for name, layout in layouts.items():
            try:
                style.layout(name, layout)
            except tk.TclError as error:
                # У чужій темі ttk потрібних елементів може не бути — тоді
                # лишається типова розкладка, з рамкою. Не падаємо, але й не
                # мовчимо: інакше «звідки канавка» довелось би шукати наосліп.
                logger.debug(f"Розкладку {name} не замінено: {error}")
        style.configure("Table.Treeview", background=c["card"],
                        fieldbackground=c["card"], foreground=p["fg"],
                        rowheight=row, borderwidth=0, relief="flat")
        style.configure("Table.Treeview.Heading", background=c["card"],
                        foreground=p["muted"], font=("Segoe UI", 9, "bold"),
                        relief="flat", borderwidth=0, padding=(8, 8))
        style.map("Table.Treeview.Heading",
                  background=[("active", c["hover"])],
                  foreground=[("active", p["fg"])],
                  relief=[("active", "flat"), ("pressed", "flat")])
        style.map("Table.Treeview", background=[("selected", p["accent"])],
                  foreground=[("selected", "#ffffff")])

    def _restyle_widgets(self) -> None:
        """Те, що ttk не фарбує сам: журнал, списки, шапка."""
        p = self.palette
        if getattr(self, "farm_label", None) is not None:
            previous = self._farm_state
            self._farm_state = ""
            self._set_farm_state(previous or "idle")
        if getattr(self, "log", None) is not None:
            self.log.configure(bg=self.cards["card"], fg=p["fg"],
                               insertbackground=p["fg"])
            self.log.tag_configure("time", foreground=p["muted"])
            for tag, colour in (("ok", p["ok"]), ("warn", p["warn"]), ("err", p["err"])):
                self.log.tag_configure(tag, foreground=colour)
        for name in ("prio_list", "watch_list", "block_list"):
            box = (
                getattr(getattr(self, "settings_tab", None), name, None)
                or getattr(self, name, None)
            )
            if box is not None:
                box.configure(bg=p["alt"], fg=p["fg"], selectbackground=p["accent"],
                              selectforeground="#ffffff", highlightthickness=0)
        if getattr(self, "tiles_canvas", None) is not None:
            self.tiles_canvas.configure(bg=self.cards["page"])
            self.tiles_holder.configure(bg=self.cards["page"])
            # Плитки — не віджети, а намальовані фігури: `configure` до них не
            # дістанеться, тож при зміні теми їх треба покласти заново. Без
            # цього інвентар лишався б у кольорах попередньої теми до
            # наступного читання, тобто до години.
            if self._last_inventory is not None:
                self._render_tiles(self._last_inventory)
        # `conn_label` і `status_label` тут більше не згадані навмисно: вони
        # стали `CTkLabel`, фарбуються разом з рештою через `_painted` нижче,
        # а `foreground` цей віджет не знає взагалі.
        if getattr(self, "title_label", None) is not None:
            # CTkLabel: колір тексту зветься інакше, ніж у ttk
            self.title_label.configure(text_color=p["accent"])
        if getattr(self, "root", None) is not None:
            self.root.configure(bg=p["bg"])
        # CustomTkinter про нашу палітру не знає: віджети лишились би в тих
        # кольорах, з якими їх створили, і вкладка «Налаштування» після
        # перемикання теми була б чужого кольору до перезапуску
        for widget, options in getattr(self, "_painted", []):
            try:
                widget.configure(**{name: self._colour(key)
                                    for name, key in options.items()})
            except tk.TclError as error:
                # Найчастіше віджет просто знищили — тоді фарбувати нема що.
                # Але той самий виняток дає й невідомий параметр, а це вже наша
                # помилка: віджет мовчки лишиться в чужих кольорах. `debug`, бо
                # перше буває штатно, а друге треба мати змогу побачити.
                logger.debug(f"Не перефарбовано {widget!r}: {error}")

    # ------------------------------------------------------------ розкладка

    def _build_layout(self) -> None:
        pal = self.palette
        # Шапка — така сама картка, як на вкладці «Майнінг»: заокруглена, з
        # тонкою межею замість `ttk.Separator`. Роздільна лінія була єдиним, що
        # відділяло шапку від вкладок, і саме вона виглядала найстарішою.
        top = self._paint(
            ctk.CTkFrame(self.root, corner_radius=12, border_width=1),
            fg_color="card", border_color="line",
        )
        top.pack(fill="x", padx=PAD, pady=(8, 0))
        row = ctk.CTkFrame(top, fg_color="transparent")
        row.pack(fill="x", padx=PAD, pady=8)
        # Бейдж стану: жива крапка + підпис. Крапка дихає, поки фарм іде, і
        # завмирає в усіх інших станах — рух помітний боковим зором, тож не
        # доводиться вчитуватись у текст, щоб зрозуміти, чи є робота.
        #
        # Бейдж свідомо лишається на `tk.Frame` і `tk.Label`. `PulseDot` — це
        # `tk.Canvas`, який змішує колір ореолу з кольором тла й тому мусить
        # знати тло точним рядком; `_set_farm_state` перефарбовує підпис через
        # `bg`/`fg`, яких у `CTkLabel` немає взагалі. Переведення коштувало б
        # переписування обох, а виграшу не дало б: плашка без заокруглень тут
        # не видна — вона того самого кольору, що й картка навколо.
        badge = tk.Frame(row, bg=pal["alt"])
        badge.pack(side="left")
        self.farm_dot = PulseDot(badge, background=pal["alt"], colour=pal["fg"])
        self.farm_dot.pack(side="left", padx=(6, 0))
        self.farm_label = tk.Label(
            badge, text=t("farm_idle"), font=("Segoe UI", 10, "bold"),
            bg=pal["alt"], fg=pal["fg"], padx=6, pady=2,
        )
        self.farm_label.pack(side="left")
        self._set_farm_state("idle")
        self.status_var = tk.StringVar(value=t("starting"))
        self.status_label = self._paint(
            ctk.CTkLabel(row, textvariable=self.status_var, anchor="w",
                         font=("Segoe UI", 13, "bold")),
            text_color="fg",
        )
        self.status_label.pack(side="left", padx=(12, 0), fill="x", expand=True)
        self.conn_var = tk.StringVar(value="")
        self.conn_label = self._paint(
            ctk.CTkLabel(row, textvariable=self.conn_var, anchor="e",
                         font=("Segoe UI", 11)),
            text_color="muted",
        )
        self.conn_label.pack(side="right")

        # `CTkTabview` замість `ttk.Notebook`: заокруглена смуга замість
        # прямокутних язичків. Перехід дешевий саме тому, що вкладки ніде не
        # перемикаються з коду — жодного `.select()` у проєкті немає, тож
        # прив'язки до їхніх назв (а вони перекладені дев'ятьма мовами) теж.
        c = self.cards
        tabs = ctk.CTkTabview(
            self.root, corner_radius=12, fg_color=c["page"],
            # По центру — за словом людини. Щоб смуга при цьому не виглядала
            # загубленою в порожнечі, кнопки робимо помітно більшими: своєї
            # ширини `CTkTabview` задати не дає, тож єдиний важіль — шрифт,
            # за яким кнопка й розтягується.
            anchor="center",
            segmented_button_font=("Segoe UI", 16, "bold"),
            segmented_button_selected_color=self.palette["accent"],
            segmented_button_selected_hover_color=self.palette["accent"],
            segmented_button_unselected_color=c["card"],
            segmented_button_unselected_hover_color=c["hover"],
            text_color=self.palette["fg"],
        )
        tabs.pack(fill="both", expand=True, padx=PAD, pady=(8, 8))
        self._build_mining_tab(tabs)
        self._build_channels_tab(tabs)
        self._build_inventory_tab(tabs)
        self._build_settings_tab(tabs)
        # Смуга вже існує — можна вмикати перелив, якщо його обрали минулого разу
        self._apply_progress_style()






    def _export_tables(self) -> None:
        """Пише CSV і HTML в теку стану — туди ж, де історія і журнал."""
        from core import export
        from core.config import STATE_DIR

        try:
            paths = export.write_all(
                STATE_DIR,
                entries=self._twitch.history.entries(),
                campaigns=self._twitch.campaigns,
            )
        except OSError as error:
            messagebox.showerror(WINDOW_TITLE, t("export_fail", error=error))
            return
        listing = "\n".join(str(path) for path in paths)
        messagebox.showinfo(WINDOW_TITLE, t("export_ok", listing=listing))
        self._append_log(t("export_ok", listing=listing).replace("\n", " "), "ok")

    def _build_settings_tab(self, tabs: ctk.CTkTabview) -> None:
        from gui.settings_tab import SettingsTab

        self.settings_tab = SettingsTab(self, tabs)


    # ------------------------------------------------------------ дії користувача

    def _send(self, kind: CommandType, argument: str = "") -> None:
        self._twitch.control.send(Command(kind, argument))

    def _toggle_pause(self) -> None:
        if self._twitch.paused:
            self._send(CommandType.RESUME)
            self.pause_btn.configure(text=t("pause"))
            self._set_farm_state("going" if self._watching_name else "idle")
        else:
            self._send(CommandType.PAUSE)
            self.pause_btn.configure(text=t("resume"))
            self._set_farm_state("paused")

    def _priority_add(self) -> None:
        game = self.settings_tab.prio_entry.get().strip()
        if game and game not in self.settings_tab.prio_list.get(0, "end"):
            self.settings_tab.prio_list.insert("end", game)
            self.settings_tab.prio_entry.delete(0, "end")
            self._send(CommandType.PRIORITY_ADD, game)

    def _priority_remove(self) -> None:
        selection = self.settings_tab.prio_list.curselection()
        if selection:
            game = self.settings_tab.prio_list.get(selection[0])
            self.settings_tab.prio_list.delete(selection[0])
            self._send(CommandType.PRIORITY_REMOVE, game)

    def _block_add(self) -> None:
        game = self.settings_tab.block_entry.get().strip()
        if game and game not in self.settings_tab.block_list.get(0, "end"):
            self.settings_tab.block_list.insert("end", game)
            self.settings_tab.block_entry.delete(0, "end")
            self._send(CommandType.EXCLUDE_ADD, game)

    def _block_remove(self) -> None:
        selection = self.settings_tab.block_list.curselection()
        if selection:
            game = self.settings_tab.block_list.get(selection[0])
            self.settings_tab.block_list.delete(selection[0])
            self._send(CommandType.EXCLUDE_REMOVE, game)

    def _watch_add(self) -> None:
        game = self.settings_tab.watch_entry.get().strip()
        if game and game not in self.settings_tab.watch_list.get(0, "end"):
            self.settings_tab.watch_list.insert("end", game)
            self.settings_tab.watch_entry.delete(0, "end")
            self._save_watchlist()

    def _watch_remove(self) -> None:
        selection = self.settings_tab.watch_list.curselection()
        if selection:
            self.settings_tab.watch_list.delete(selection[0])
            self._save_watchlist()

    def _save_watchlist(self) -> None:
        """Пишемо напряму, без черги команд: це налаштування, не дія ядра.

        Ядро читає список аж наступного разу, коли перечитує інвентар, — і це
        правильно: додавши гру, людина хоче знати про майбутні кампанії, а не
        отримати негайний залп про все, що вже є.
        """
        settings = self._twitch.settings
        settings.watch_games = list(self.settings_tab.watch_list.get(0, "end"))
        settings.touch()
        settings.save()

    def _language_changed(self, _chosen: object = None) -> None:
        label = self.settings_tab.lang_var.get()
        if label == t("language_auto"):
            code = "auto"
        else:
            code = next((item for item, name in NAMES.items() if name == label), "uk")
        self._twitch.settings.language = code
        self._twitch.settings.save()
        messagebox.showinfo(WINDOW_TITLE, t("language_restart"))

    def _open_log_dir(self) -> None:
        """Відкриває теку журналу в провіднику — і створює її, якщо треба.

        Кнопка потрібніша за поле вводу: людина, яка прийшла по журнал, хоче
        його побачити, а не дізнатись шлях.
        """
        folder = log_file(self._twitch.settings.log_dir).parent
        try:
            folder.mkdir(parents=True, exist_ok=True)
            webbrowser.open(folder.as_uri())
        except OSError as error:
            messagebox.showwarning(
                WINDOW_TITLE, t("log_open_failed", error=str(error)))

    def _open_about(self) -> None:
        """Окреме вікно «Про програму»: опис, посилання, версія, автор."""
        p, c = self.palette, self.cards
        window = ctk.CTkToplevel(self.root, fg_color=c["page"])
        window.title(t("about_title"))
        window.geometry("520x360")
        window.resizable(False, False)
        window.transient(self.root)
        # ⚠️ Без цього вікно з'являється ЗА головним: CustomTkinter створює
        # Toplevel і піднімає його не одразу, тож `lift` мусить пройти після
        # того, як Tk намалює вікно.
        window.after(200, lambda: window.lift())

        body = ctk.CTkFrame(window, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=PAD * 2, pady=PAD * 2)
        ctk.CTkLabel(body, text=WINDOW_TITLE, anchor="w",
                     font=("Segoe UI", 18, "bold"),
                     text_color=p["fg"]).pack(anchor="w")
        ctk.CTkLabel(body, text=t("about_text"), anchor="w", justify="left",
                     wraplength=440, text_color=p["muted"]).pack(
            anchor="w", fill="x", pady=(8, 0))

        links = ctk.CTkFrame(body, fg_color="transparent")
        links.pack(anchor="w", fill="x", pady=(PAD, 0))
        # Вікі першою: там пояснено, як усе працює, і саме туди має піти
        # людина, а не в код.
        for label, url in (
            (t("about_wiki"), f"https://github.com/{GITHUB_REPO}/wiki"),
            (t("about_repo"), f"https://github.com/{GITHUB_REPO}"),
            (t("about_releases"), f"https://github.com/{GITHUB_REPO}/releases"),
        ):
            self._button(links, label, lambda link=url: webbrowser.open(link),
                         width=140).pack(side="left", padx=(0, 8))

        ctk.CTkLabel(body, text=t("about_author", version=__version__), anchor="w",
                     text_color=p["muted"]).pack(anchor="w", fill="x", pady=(PAD, 0))
        ctk.CTkLabel(body, text=t("about_thanks"), anchor="w", justify="left",
                     wraplength=440, text_color=p["muted"]).pack(
            anchor="w", fill="x", pady=(6, 0))
        self._button(body, t("close"), window.destroy).pack(anchor="e", pady=(PAD, 0))

    def _preset_changed(self, _chosen: object = None) -> None:
        """Обраний набір кольорів. Застосовується одразу, без перезапуску."""
        label = self.settings_tab.preset_var.get()
        name = next(
            (key for key in PRESETS if t(f"theme_{key or 'builtin'}") == label), "",
        )
        self._twitch.settings.theme_preset = name
        self._twitch.settings.save()
        self._load_palette(self._twitch.settings.dark_theme)
        self._apply_theme()
        self._apply_progress_style()

    def _export_theme(self) -> None:
        """Зберігає поточні кольори у theme.json — щоб було з чого починати."""
        if export_theme(THEME_FILE, self.palette, self.cards):
            messagebox.showinfo(WINDOW_TITLE, t("theme_saved", path=str(THEME_FILE)))
        else:
            messagebox.showwarning(WINDOW_TITLE, t("theme_save_failed"))

    def _mode_changed(self) -> None:
        self._twitch.settings.farm_mode = PriorityMode[self.settings_tab.mode_var.get()]
        # ⚠️ Зберігаємо одразу. Раніше запис на диск траплявся сам собою: RELOAD
        # веде ядро в LOAD_INVENTORY, а там уже є `save()`. Але на паузі та
        # стадія відводиться в IDLE, і збереження не стається взагалі — вибір
        # доживав до диска тільки при штатному виході. Рядок дешевий, а
        # поведінка перестає залежати від чужого ланцюжка.
        self._twitch.settings.save()
        self._send(CommandType.RELOAD)

    def _autostart_changed(self) -> None:
        """Показуємо те, що вийшло насправді, а не те, що просили.

        Запис у реєстр може не вдатись — політика, антивірус, обмежений
        профіль. Галочка, яка стоїть, коли автозапуску немає, гірша за
        відсутність галочки взагалі.
        """
        got = autostart.apply(self.settings_tab.boot_var.get())
        self.settings_tab.boot_var.set(got)
        # Намір зберігаємо окремо від реєстру: якщо запис колись зникне,
        # програма має знати, що його ставили, і повернути на місце.
        self._twitch.settings.autostart = got
        self._append_log(
            t("boot_on") if got else t("boot_off"),
            "ok" if got == self.settings_tab.boot_var.get() else "warn",
        )

    def _image_size_changed(self, _value: object = None) -> None:
        """Новий розмір застосовується одразу, без перезапуску й без мережі.

        Значення беремо зі змінної, а не з аргументу: `CTkSlider` подає туди
        дробове число, а розмір картинки цілий — і в `size_var` воно вже
        округлене.
        """
        size = self.settings_tab.size_var.get()
        if size == self._twitch.settings.image_size:
            return
        self._twitch.settings.image_size = size
        self._twitch.settings.save()
        self.settings_tab.size_label.configure(text=f"{self._image_size} px")
        # мініатюри вже готові під старий розмір — доведеться зібрати наново
        self._images.clear()
        self._apply_theme()
        self._send(CommandType.RELOAD)

    def _misc_changed(self) -> None:
        settings = self._twitch.settings
        tab = self.settings_tab
        choice_was = (settings.farm_cosmetics, settings.items_first)
        settings.farm_cosmetics = tab.badges_var.get()
        settings.items_first = tab.items_var.get()
        settings.start_in_tray = tab.autostart_var.get()
        settings.dark_theme = tab.dark_var.get()
        images_were = settings.drop_images
        settings.drop_images = tab.images_var.get()
        settings.check_updates = tab.updates_var.get()
        settings.hint_links = tab.hints_var.get()
        settings.primary_pc = tab.primary_var.get()
        settings.progress_style = "rainbow" if tab.rainbow_var.get() else "state"
        settings.skip_hopeless = tab.hopeless_var.get()
        settings.keep_log = tab.keeplog_var.get()
        settings.log_dir = tab.logdir_var.get().strip()
        settings.save()
        # CustomTkinter тримає власне поняття теми, і без цього рядка його
        # віджети лишались би світлими в темному вікні (й навпаки)
        ctk.set_appearance_mode("dark" if settings.dark_theme else "light")
        self._load_palette(settings.dark_theme)
        self._apply_theme()
        self._apply_progress_style()
        if ((settings.drop_images != images_were and settings.drop_images)
                or choice_was != (settings.farm_cosmetics, settings.items_first)):
            # щойно ввімкнули — перечитуємо інвентар, інакше картинки
            # з'явились би аж за годину, разом із наступним оновленням;
            # те саме з вибором «предмети чи значки»
            self._send(CommandType.RELOAD)


    def _reload_now(self) -> None:
        """Ручне «спитати Twitch просто зараз».

        Команда лягає в чергу й виконається на початку наступної ітерації —
        і поки цикл сидить у довгій стадії, кнопка на вигляд не робить нічого.
        Тому пишемо в журнал одразу: натиснуто, чекаємо. Мовчазна кнопка
        змушує тиснути її ще раз, а другий RELOAD нічого не пришвидшує.
        """
        self._append_log(t("reload_log"))
        self._send(CommandType.RELOAD)

    def _telegram_changed(self) -> None:
        self._twitch.settings.telegram["enabled"] = self.settings_tab.tg_var.get()
        self._twitch.settings.touch()
        # CTkLabel — не ttk.Label: у нього немає доступу за ключем, лише
        # `configure`, і синтаксис `hint["text"] = …` тут падає в рантаймі
        self.settings_tab.tg_hint.configure(text=self._telegram_hint())

    def _telegram_hint(self) -> str:
        """Одним рядком: чи бот узагалі готовий працювати.

        Галочка «Увімкнено» сама по собі нічого не варта — без токена й чату
        бот мовчить, і раніше про це не було сказано ніде, крім журналу.
        """
        telegram = self._twitch.settings.telegram
        if not telegram["bot_token"]:
            return t("tg_hint_none")
        if not telegram["chat_ids"]:
            return t("tg_hint_nochat")
        return t("tg_hint_ok")

    def _discord_changed(self, _event: object = None) -> None:
        """Зберігає адресу вебхука і каже, чи вона схожа на справжню.

        Перевірка навмисно поверхнева: адреса або починається як вебхук
        Discord, або ні. Ходити по ній із перевірочним запитом на кожен
        натиск клавіші означало б слати в чужий канал сміття.
        """
        settings = self._twitch.settings
        value = self.settings_tab.discord_entry.get().strip()
        if value and not value.startswith((
                "https://discord.com/api/webhooks/",
                "https://discordapp.com/api/webhooks/",
                "https://canary.discord.com/api/webhooks/")):
            self._append_log(t("discord_bad_url"), "warn")
            return
        if value == (settings.discord_webhook or ""):
            return
        settings.discord_webhook = value
        settings.save()
        self._append_log(
            t("discord_saved") if value else t("discord_off"), "ok")

    def _open_telegram_setup(self) -> None:
        from gui.telegram_setup import TelegramSetup

        window = TelegramSetup(self.root, self._twitch.settings,
                               self.palette, self.cards)
        # підказка й галочка мають наздогнати те, що майстер зберіг
        window.bind("<Destroy>", lambda _event: self._telegram_saved(), add=True)

    def _telegram_saved(self) -> None:
        try:
            telegram = self._twitch.settings.telegram
            self.settings_tab.tg_var.set(telegram["enabled"])
            self.settings_tab.tg_hint.configure(text=self._telegram_hint())
        except tk.TclError:
            pass  # вікно вже закривають

    # ------------------------------------------------------------ події ядра

    def _on_event(self, event: Event) -> None:
        try:
            self._render(event)
        except tk.TclError:
            pass  # вікно вже знищене

    def _render(self, event: Event) -> None:
        """Показує подію у вікні. Маршрути — нижче, по одному методу на подію.

        Раніше тут стояла драбина з дев'ятнадцяти `elif isinstance`, і такі
        самі драбини були в журналі та в Telegram. Нову подію доводилось
        вписувати в три місця; забути одне не заважало нічому, крім людини,
        яка так і не бачила того, про що програма хотіла сказати.
        """
        SHOW.dispatch(event, owner=self)

    @SHOW.on(WindowVisibility)
    def _show_visibility(self, event: WindowVisibility) -> None:
        # Ховати нема куди, поки трей не піднявся: вікно зникло б, а
        # повернути його не було б чим.
        if event.visible:
            self.show_window()
        elif self._tray_available:
            self.hide_to_tray()

    @SHOW.on(StatusChanged)
    def _show_status(self, event: StatusChanged) -> None:
        self.status_var.set(event.text)
        self._farm_from_status(event.text)

    @SHOW.on(LogLine)
    def _show_line(self, event: LogLine) -> None:
        self._append_log(event.text)

    @SHOW.on(LoginRequired)
    def _show_login(self, event: LoginRequired) -> None:
        self._append_log(t("login_needed", code=event.user_code), "warn")

    @SHOW.on(LoggedIn)
    def _show_logged_in(self, event: LoggedIn) -> None:
        self._append_log(t("logged_in", user_id=event.user_id), "ok")

    @SHOW.on(WatchingChanged)
    def _show_watching(self, event: WatchingChanged) -> None:
        if event.channel is None:
            self.channel_var.set("—")
            self.title_var.set("")
            self._growing.clear()
            self.drop_var.set(t("drop_unknown"))
            self._set_progress(0)
            self._set_farm_state("idle")
            return
        if event.channel.name != self._watching_name:
            # інший канал — інші дропи; старі рядки більше не про це
            self._growing.clear()
            self._watching_name = event.channel.name
        self.channel_var.set(
            f"{event.channel.name}  ·  {event.channel.game or t('no_game')}"
        )
        if event.channel.idle:
            self._growing.clear()
            self.drop_var.set(t("idle_progress"))
            self._set_progress(0)
        # Категорія «Special Events» не каже, у що грають, — гра названа
        # в заголовку трансляції. Ріжемо довгий: у турнірних заголовках
        # після назви йде перелік команд і хештеги.
        title = " ".join(event.channel.stream_title.split())
        self.title_var.set(title if len(title) <= 90 else title[:87] + "…")
        if not self._twitch.paused:
            self._set_farm_state("going")

    @SHOW.on(DropProgress)
    def _show_progress(self, event: DropProgress) -> None:
        # Кампанія попереду гри: «EWC 2026» каже, за що дроп, а «Special
        # Events» — лише те, що це подієва категорія Twitch.
        where = event.campaign or event.game
        if event.campaign and event.campaign != event.game:
            where = f"{event.campaign} · {event.game}"
        self._growing[event.drop_name] = (
            monotonic(), where,
            event.current_minutes, event.required_minutes,
        )
        self._render_growing()
        self._set_farm_state("going")

    @SHOW.on(DropClaimed)
    def _show_claimed(self, event: DropClaimed) -> None:
        self._append_log(
            t("claimed_log", rewards=event.rewards, game=event.game), "ok")
        party = getattr(self, "confetti", None)
        if party is not None:
            party.burst()

    @SHOW.on(ProtocolStale)
    def _show_protocol(self, event: ProtocolStale) -> None:
        if event.storm:
            self._append_log(t("protocol_storm_log"), "warn")
        else:
            self._append_log(
                t("protocol_stale_log", names=", ".join(event.operations)), "err",
            )

    @SHOW.on(CampaignAppeared)
    def _show_new_campaigns(self, event: CampaignAppeared) -> None:
        for item in event.campaigns:
            self._append_log(
                t("new_campaign_log",
                  name=item.name.strip(), game=item.game,
                  drops=item.total_drops,
                  unit=plural(item.total_drops,
                              t("tg_drop_one"), t("tg_drop_few"), t("tg_drop_many"))),
                "ok",
            )

    @SHOW.on(UpdateAvailable)
    def _show_update(self, event: UpdateAvailable) -> None:
        if event.files == 0:
            self._append_log(t("update_hashes", version=event.version), "ok")
            return
        what = plural(event.files, t("file_one"), t("file_few"), t("file_many"))
        size = human_size(event.bytes_to_fetch)
        self._append_log(
            t("update_ready_log", version=event.version, files=event.files,
              unit=what, size=size), "ok",
        )
        self._pending_update = t(
            "update_ask", version=event.version, files=event.files,
            unit=what, size=size)
        self._maybe_ask_update()

    @SHOW.on(AccountLinkLost)
    def _show_link_lost(self, event: AccountLinkLost) -> None:
        self._append_log(
            t("link_lost_log", names=", ".join(event.campaigns),
              minutes=event.minutes_lost), "err")

    @SHOW.on(AccountLinkNeeded)
    def _show_link_hint(self, event: AccountLinkNeeded) -> None:
        names = ", ".join(f"{c.name} ({c.game})" for c in event.campaigns[:5])
        self._append_log(t("link_hint_log", names=names), "warn")
        # Посилання окремими рядками: у журналі їх можна виділити й скопіювати,
        # а вставляти адресу в загальний рядок означало б зробити його нечитним.
        for item in event.campaigns[:5]:
            if item.url:
                self._append_log(f"  {item.url}", "muted")

    @SHOW.on(TwinPaused)
    def _show_twin_paused(self, event: TwinPaused) -> None:
        self._append_log(t("twin_waiting" if event.main else "twin_paused",
                           host=event.host, me=platform.node()), "warn")

    @SHOW.on(TwinResumed)
    def _show_twin_resumed(self, event: TwinResumed) -> None:
        self._append_log(t("twin_resumed", host=event.host, me=platform.node()), "ok")

    @SHOW.on(TwinSuspected)
    def _show_twin_suspected(self, event: TwinSuspected) -> None:
        self._append_log(t("twin_suspected"), "warn")

    @SHOW.on(UpdateFailed)
    def _show_update_failed(self, event: UpdateFailed) -> None:
        self._append_log(t("update_fail_log", reason=event.reason), "err")

    @SHOW.on(ProgressStalled)
    def _show_stalled(self, event: ProgressStalled) -> None:
        why = (
            t("stall_else", name=event.counted_elsewhere)
            if event.counted_elsewhere
            else t("stall_manual")
        )
        self._append_log(
            t("stall_log", minutes=event.minutes_without_progress,
              channel=event.channel_name, why=why), "err"
        )
        self._set_farm_state("stalled")

    @SHOW.on(WatchUncounted)
    def _show_uncounted(self, event: WatchUncounted) -> None:
        self._append_log(t("uncounted_log", channel=event.channel_name), "err")
        self._set_farm_state("uncounted")

    @SHOW.on(ConnectionLost)
    def _show_conn_lost(self, event: ConnectionLost) -> None:
        self.conn_var.set(t("conn_lost_badge"))
        self._append_log(t("conn_lost_log", reason=event.reason), "err")

    @SHOW.on(ConnectionRestored)
    def _show_conn_ok(self, event: ConnectionRestored) -> None:
        self.conn_var.set("")
        self._append_log(
            t("conn_ok_log", seconds=round(event.downtime_seconds)), "ok"
        )

    @SHOW.on(WebsocketStatus)
    def _show_websockets(self, event: WebsocketStatus) -> None:
        self._render_websockets(event)

    @SHOW.on(ChannelsUpdated)
    def _show_channels(self, event: ChannelsUpdated) -> None:
        self._render_channels(event)

    @SHOW.on(InventoryUpdated)
    def _show_inventory(self, event: InventoryUpdated) -> None:
        self._render_inventory(event)



    def _render_websockets(self, event: WebsocketStatus) -> None:
        """Зводить стан усіх зʼєднань в один рядок.

        Раніше кожен із восьми вебсокетів писав у це саме поле, і видно було лише
        того, хто озвався останнім — рядок стрибав і показував випадкові 3 топіки
        замість реальної картини.
        """
        self._ws_state[event.index] = (event.status, event.topics)
        topics = sum(topics for _status, topics in self._ws_state.values())
        connected = sum(
            1 for status, _t in self._ws_state.values() if status == "підключено"
        )
        total = len(self._ws_state)
        if connected == total:
            state = t("ws_all", n=total)
        else:
            state = t("ws_some", ok=connected, total=total)
        self.conn_var.set(t("ws_line", state=state, topics=topics))
    # ------------------------------------------------------------ цикл Tk

    def hide_to_tray(self) -> None:
        """Ховає вікно, лишаючи майнер працювати."""
        self.root.withdraw()

    def confirm_quit(self) -> None:
        """Питає підтвердження перед зупинкою.

        Кнопка стоїть поряд зі «Згорнути в трей», а наслідки в них протилежні:
        промах коштував би недофармленого дропа. Показуємо, скільки саме
        втрачається, щоб вибір був свідомим.
        """
        campaign = self._twitch.active_campaign()
        detail = ""
        if campaign is not None and (drop := campaign.next_drop) is not None:
            detail = t("quit_detail", name=drop.name, have=drop.minutes,
                       need=drop.required_minutes, left=drop.minutes_left)
        if messagebox.askyesno(
            t("quit_miner"),
            t("quit_ask", detail=detail),
            icon="warning",
            default="no",
            parent=self.root,
        ):
            self.request_close()

    def _maybe_ask_update(self) -> None:
        """Питає про оновлення тоді, коли є кому відповідати.

        ⚠️ Раніше `askyesno` викликався прямо з обробника події. Перевірка
        оновлень іде на старті майнера, тому питання виринало ПЕРЕД тим, як
        з'явиться вікно: людина бачила голий діалог посеред екрана, ще не
        побачивши самої програми. А коли програма піднімалась одразу в трей,
        питання зависало поверх чужих вікон, і звідки воно — не зрозуміло.

        Тому подію запам'ятовуємо, а питаємо, коли вікно намальоване й видиме.
        Сховане в трей не чіпаємо: спитаємо, щойно його розгорнуть.
        """
        if self._pending_update is None or not self._ui_ready:
            return
        if self._asking_update:
            return
        try:
            if not self.root.winfo_viewable():
                return
        except tk.TclError:
            return
        question = self._pending_update
        self._pending_update = None
        self._asking_update = True
        try:
            # `parent` обов'язковий: без нього діалог — окреме вікно верхнього
            # рівня, яке Windows може підняти поперед програми й показати
            # окремою кнопкою на панелі задач.
            agreed = messagebox.askyesno(WINDOW_TITLE, question,
                                         parent=self.root)
        finally:
            self._asking_update = False
        if agreed:
            self._send(CommandType.APPLY_UPDATE)

    def show_window(self) -> None:
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()
        # людина щойно розгорнула вікно — саме час спитати те, що чекало
        self._maybe_ask_update()

    def on_window_x(self) -> None:
        """Хрестик згортає в трей, а не вбиває майнер.

        Поки трей живий, закриття вікна не має зупиняти фарм: користувач майже
        завжди хоче прибрати вікно з очей, а не втратити години перегляду.
        Вихід — через меню трея або кнопку в ньому.
        """
        if self._tray_available:
            self.hide_to_tray()
        else:
            self.request_close()

    def request_close(self) -> None:
        self._closed.set()
        self._twitch.request_stop()

    @property
    def close_requested(self) -> bool:
        return self._closed.is_set()

    def start(self) -> None:
        if self._poll_task is None:
            self._poll_task = asyncio.create_task(self._poll())

    async def _poll(self) -> None:
        """Крутить цикл подій Tk усередині asyncio замість mainloop()."""
        while not self._closed.is_set():
            try:
                self.root.update()
            except tk.TclError:
                break  # вікно закрили
            # перший успішний `update()` означає, що вікно вже намальоване
            self._ui_ready = True
            self._maybe_ask_update()
            try:
                is_hidden = self.root.state() == "withdrawn"
            except tk.TclError:
                break
            tick = 0.35 if is_hidden else TK_TICK
            await asyncio.sleep(tick)


    async def wait_until_closed(self) -> None:
        await self._closed.wait()

    def stop(self) -> None:
        if self._poll_task is not None:
            self._poll_task.cancel()
            self._poll_task = None
        try:
            self.root.destroy()
        except tk.TclError:
            pass
