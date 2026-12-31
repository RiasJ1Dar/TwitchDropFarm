"""Вкладка «Майнінг»: що фармиться зараз, що далі, журнал подій.

Екран відповідає на одне питання — скільки лишилось до нагороди. Тому саме це
число найбільше, а решта навмисно тихіша.
"""
from __future__ import annotations

import logging
import tkinter as tk
from datetime import datetime, timedelta
from time import monotonic
from typing import TYPE_CHECKING, Any

import customtkinter as ctk

from core.i18n import t
from gui.celebrate import Confetti
from gui.flow_bar import FlowBar
from gui.pulse import blend
from gui.scale import px, tk_face
from gui.widgets import PAD, shorten, span

if TYPE_CHECKING:
    from core.client import MinerClient as Twitch
    from gui.choice import Pages
    from gui.pulse import PulseDot

logger = logging.getLogger("TwitchDrops")

# Індикатор у шапці: чи фарм насправді крутиться, а не лише «Дивимось».
FARM_BADGE = {
    "going": ("farm_going", "ok"),
    "stalled": ("farm_stalled", "err"),
    "uncounted": ("farm_uncounted", "err"),
    "paused": ("farm_paused", "warn"),
    "idle": ("farm_idle", "fg"),
}

# Скільки тримаємо дроп у списку «зараз фармимо» без нового прогресу.
# Хвилина — крок підтвердження, тож три дає запас на повтори, але не
# настільки великий, щоб у списку висіли кампанії з минулого каналу.
GROWING_WINDOW = 3 * 60
# Скільки рядків під головною нагородою. Більше витіснило б журнал.
GROWING_LINES = 3


class MiningTabMixin:
    """Міксин побудови та керування вкладкою «Майнінг»."""

    GROWING_WINDOW: int = GROWING_WINDOW
    GROWING_LINES: int = GROWING_LINES

    root: tk.Tk
    palette: dict[str, str]
    cards: dict[str, str]
    _twitch: Twitch
    _growing: dict[str, tuple[float, str, int, int]]
    _farm_state: str
    _rainbow_job: str | None
    farm_label: tk.Label
    farm_dot: PulseDot | None
    farm_pill: ctk.CTkFrame
    progress: FlowBar
    hero_var: tk.StringVar
    where_var: tk.StringVar
    left_var: tk.StringVar
    eta_var: tk.StringVar
    minutes_var: tk.StringVar
    percent_var: tk.StringVar
    drop_var: tk.StringVar
    drop_label: ctk.CTkLabel
    channel_var: tk.StringVar
    title_var: tk.StringVar
    claimed_var: tk.StringVar
    confetti: Confetti
    log: tk.Text

    if TYPE_CHECKING:
        def _paint(self, widget: Any, **options: str) -> Any: ...
        def _panel(self, parent: tk.Misc) -> ctk.CTkFrame: ...
        _text: Any
        _button: Any
        def _scrollbar(self, parent: tk.Misc, command: Any) -> ctk.CTkScrollbar: ...
        def _inset(self) -> int: ...
        def _set_progress(self, percent: float) -> None: ...
        def _progress_colour(self) -> str: ...
        def _build_side_column(self, side: tk.Misc) -> None: ...
        def _reload_now(self) -> None: ...

    # ------------------------------------------------------------ побудова

    def _build_mining_tab(self, tabs: Pages) -> None:
        body = ctk.CTkFrame(tabs.add(t("tab_mining")), fg_color="transparent")
        body.pack(fill="both", expand=True)

        # Дві колонки. Права фіксована: без неї на широкому моніторі пів вікна
        # лишалось порожнім, бо журнал розтягувався на всю ширину.
        side = ctk.CTkFrame(body, fg_color="transparent", width=320)
        side.pack(side="right", fill="y", padx=(PAD, 0))
        side.pack_propagate(False)  # інакше колонка стиснеться під вміст
        self._build_side_column(side)

        main = ctk.CTkFrame(body, fg_color="transparent")
        main.pack(side="left", fill="both", expand=True)
        self._build_hero(main)
        self._build_log(main)

    def _build_hero(self, parent: tk.Misc) -> None:
        card = self._panel(parent)
        card.pack(fill="x")
        inner = ctk.CTkFrame(card, fg_color="transparent")
        inner.pack(fill="x", padx=24, pady=20)

        self.hero_var = tk.StringVar(value=t("drop_unknown"))
        self.where_var = tk.StringVar()
        self.left_var = tk.StringVar()
        self.eta_var = tk.StringVar()
        head = ctk.CTkFrame(inner, fg_color="transparent")
        head.pack(fill="x")
        head.grid_columnconfigure(0, weight=1)
        self._text(head, t("farming_now"), strong=True, colour="muted").grid(
            row=0, column=0, sticky="w")
        self._text(head, variable=self.hero_var, size=26, strong=True).grid(
            row=1, column=0, sticky="ew", pady=(4, 2))
        self._text(head, variable=self.where_var, colour="muted").grid(
            row=2, column=0, sticky="ew")
        # Час до нагороди — головне, заради чого відкривають вікно.
        self._text(head, variable=self.left_var, size=38, strong=True, anchor="e").grid(
            row=0, column=1, rowspan=2, sticky="se", padx=(PAD, 0))
        self._text(head, variable=self.eta_var, colour="muted", anchor="e").grid(
            row=2, column=1, sticky="e", padx=(PAD, 0))

        self.progress = self._paint(
            FlowBar(inner, height=px(12), background=self.cards["card"],
                    track=self.cards["line"], colour=self.palette["accent"]),
            background="card", track="line",
        )
        self.progress.pack(fill="x", pady=(px(14), px(8)))
        self.minutes_var = tk.StringVar()
        self.percent_var = tk.StringVar()
        numbers = ctk.CTkFrame(inner, fg_color="transparent")
        numbers.pack(fill="x")
        self._text(numbers, variable=self.minutes_var, colour="muted").pack(side="left")
        self._text(numbers, variable=self.percent_var, colour="muted").pack(side="right")
        # Канал часом роздає кілька кампаній одразу, і Twitch зараховує всі.
        # Головною стоїть найближча, решта — тут; порожній напис не займає місця.
        self.drop_var = tk.StringVar()
        self.drop_label = self._text(inner, variable=self.drop_var, colour="muted", size=13)

        self._paint(ctk.CTkFrame(inner, height=1, corner_radius=0), fg_color="line").pack(
            fill="x", pady=(14, 12))
        foot = ctk.CTkFrame(inner, fg_color="transparent")
        foot.pack(fill="x")
        self._button(foot, t("reload_inventory"), self._reload_now).pack(
            side="right", padx=(PAD, 0))
        self.channel_var = tk.StringVar(value="—")
        self._text(foot, variable=self.channel_var, size=15, strong=True).pack(
            anchor="w", fill="x")
        # заголовок трансляції — єдине місце, де названа гра, коли категорія
        # каналу «Special Events»
        self.title_var = tk.StringVar()
        self._text(foot, variable=self.title_var, colour="muted", size=13).pack(
            anchor="w", fill="x")

        # Накладка святкування: лежить поверх цієї ж картки й показується лише
        # на півтори секунди після клейму. Решту часу її не видно взагалі.
        self.confetti = Confetti(inner, background=self.cards["card"],
                                 colours=self._confetti_colours())
        self._set_progress(0)

    def _confetti_colours(self) -> tuple[str, ...]:
        p = self.palette
        return p["accent"], p["ok"], p["warn"], p["fg"]

    def _build_log(self, parent: tk.Misc) -> None:
        card = self._panel(parent)
        card.pack(fill="both", expand=True, pady=(PAD, 0))
        head = ctk.CTkFrame(card, fg_color="transparent")
        head.pack(fill="x", padx=PAD, pady=(12, 4))
        self._text(head, t("log"), strong=True, colour="muted").pack(side="left")
        self.claimed_var = tk.StringVar()
        self._text(head, variable=self.claimed_var, size=13, colour="muted").pack(side="right")
        self._show_claimed_today()
        # Журнал лишається tk.Text свідомо: у CTkTextbox інші імена кольорів,
        # а тут працюють теги (`ok`/`warn`/`err`).
        self.log = self._paint(
            tk.Text(card, height=4, width=20, wrap="word", relief="flat", borderwidth=0,
                    highlightthickness=0, font=tk_face(14), padx=px(PAD) - self._inset(),
                    spacing1=px(4), spacing3=px(4), state="disabled"),
            background="card", foreground="fg", insertbackground="fg",
        )
        # Довгий рядок переноситься під текст, а не під годину.
        self.log.tag_configure("line", lmargin2=px(56))
        self._colour_log()
        scroll = self._scrollbar(card, self.log.yview)
        self.log.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y", pady=(0, 10), padx=(0, 6))
        self.log.pack(side="left", fill="both", expand=True,
                      padx=(self._inset(), 0), pady=(0, self._inset() * 2))

    def _colour_log(self) -> None:
        p = self.palette
        self.log.tag_configure("time", foreground=p["muted"], font=tk_face(13))
        self.log.tag_configure("muted", foreground=p["muted"])
        for tag in ("ok", "warn", "err"):
            self.log.tag_configure(tag, foreground=p[tag])

    # ------------------------------------------------------------ головна картка

    def _render_growing(self, *, now: float | None = None) -> None:
        """Що справді просувається: головна нагорода й ті, що ростуть поруч.

        Раніше тут лишався останній надісланий прогрес, і на трансляції EWC це
        показувало «EWC Platinum — Special Events», хоч паралельно росла ще й
        Rocket League. Питання «яка гра фармиться» не мало відповіді у вікні.

        `now` параметром — щоб перевірка могла подати свій годинник, як це вже
        робить `_check_stall` у ядрі.
        """
        now = monotonic() if now is None else now
        for name, (at, *_rest) in list(self._growing.items()):
            if now - at > self.GROWING_WINDOW:
                del self._growing[name]
        if not self._growing:
            self._clear_hero(t("drop_unknown"))
            return
        # найближчий до завершення — першим: саме він заклеймиться раніше
        fresh = sorted(
            ((name, game, have, need)
             for name, (_at, game, have, need) in self._growing.items()),
            key=lambda row: (row[3] - row[2]) if row[3] else 1 << 30,
        )
        name, game, have, need = fresh[0]
        self.hero_var.set(shorten(name, 32))
        self.where_var.set(shorten(game, 60))
        left = max(0, need - have)
        self.left_var.set(span(left) if need else "")
        self.eta_var.set(t("eta_at", time=(
            datetime.now() + timedelta(minutes=left)).strftime("%H:%M")) if need else "")
        percent = min(100.0, have / need * 100) if need > 0 else 0.0
        self.minutes_var.set(t("inv_min", have=have, need=need))
        self.percent_var.set(f"{int(percent)}%")
        self._set_progress(percent)

        others = fresh[1:]
        lines = [
            t("growing_line", name=name, game=game, have=have, need=need)
            for name, game, have, need in others[:self.GROWING_LINES]
        ]
        if len(others) > self.GROWING_LINES:
            lines.append(t("growing_more", n=len(others) - self.GROWING_LINES))
        self._show_others("\n".join(lines))

    def _show_others(self, text: str) -> None:
        self.drop_var.set(text)
        label = getattr(self, "drop_label", None)
        if label is None:
            return
        if text:
            label.pack(anchor="w", fill="x", pady=(8, 0), after=self.progress)
        else:
            label.pack_forget()

    def _clear_hero(self, text: str) -> None:
        """Нічого не просувається: лишаємо пояснення й порожню смугу."""
        self.hero_var.set(text)
        for variable in (self.where_var, self.left_var, self.eta_var,
                         self.minutes_var, self.percent_var):
            variable.set("")
        self._show_others("")
        self._set_progress(0)

    # ------------------------------------------------------------ стан фарму

    def _set_farm_state(self, state: str) -> None:
        """Кольорова мітка в шапці: іде / стоїть / чекає.

        Рядок статусу каже, *що* робить цикл («Дивимось», «Шукаю канали»).
        Ця мітка — *чи є сенс*: хвилини ростуть чи фарм стоїть на місці.
        """
        if state not in FARM_BADGE or state == self._farm_state:
            return
        self._farm_state = state
        key, name = FARM_BADGE[state]
        colour = self.palette[name]
        ground = blend(colour, self.palette["bg"], .85)
        self.farm_label.configure(text=t(key), fg=colour, bg=ground)
        pill = getattr(self, "farm_pill", None)
        if pill is not None:
            pill.configure(fg_color=ground)
        bar = getattr(self, "progress", None)
        # Поки смуга переливається, стан кольором не показуємо: інакше два
        # правила фарбували б її по черзі й вона мигтіла б.
        if (
            bar is not None
            and hasattr(bar, "configure")
            and self._rainbow_job is None
        ):
            bar.configure(progress_color=self._progress_colour())
        dot = getattr(self, "farm_dot", None)
        if dot is None:
            return
        dot.recolour(colour=colour, background=ground)
        # Дихає лише «Іде». В решті станів рух означав би роботу, якої немає, —
        # а застигла крапка сама собою є сигналом.
        if state == "going":
            dot.start()
        else:
            dot.stop()

    def _farm_from_status(self, text: str) -> None:
        watching = t("status_watching", name="").rstrip()
        stalled = t("status_stalled", minutes="0").split("0")[0].strip()
        if text == t("status_paused"):
            self._set_farm_state("paused")
        elif text == t("status_uncounted"):
            self._set_farm_state("uncounted")
        elif watching and text.startswith(watching):
            self._set_farm_state("going")
        elif stalled and text.startswith(stalled):
            self._set_farm_state("stalled")
        elif text in (
            t("status_waiting"),
            t("status_searching"),
            t("status_picking"),
            t("status_inventory"),
            t("status_details"),
        ):
            if self._farm_state in ("stalled", "uncounted"):
                return
            self._set_farm_state("idle")

    # ------------------------------------------------------------ журнал

    def _append_log(self, text: str, tag: str = "") -> None:
        # Хто прокрутив журнал угору, той читає старе: не смикаємо його донизу.
        at_end = self.log.yview()[1] >= 0.999
        self.log.configure(state="normal")
        self.log.insert("end", datetime.now().strftime("%H:%M") + "   ", ("time", "line"))
        self.log.insert("end", f"{text}\n", (tag, "line") if tag else ("line",))
        # не даємо журналу рости нескінченно
        if int(self.log.index("end-1c").split(".")[0]) > 500:
            self.log.delete("1.0", "100.0")
        if at_end:
            self.log.see("end")
        self.log.configure(state="disabled")

    def _show_claimed_today(self) -> None:
        """Скільки нагород забрано від півночі — з історії на диску."""
        midnight = datetime.now().astimezone().replace(
            hour=0, minute=0, second=0, microsecond=0)
        taken = len(self._twitch.history.entries(since=midnight, kind="drop"))
        self.claimed_var.set(t("claimed_today", n=taken) if taken else "")
