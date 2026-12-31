"""Фабрики типових віджетів та елементів інтерфейсу GUI.

Розміри — в умовних пікселях за масштабу 100 %, див. `gui/scale.py`. Шкала
тексту навмисно коротка: 12 — підписи, 14 — усе звичайне, 16 — заголовки,
більше — лише назва нагороди й час до неї.
"""
from __future__ import annotations

import tkinter as tk
from typing import TYPE_CHECKING, Any

import customtkinter as ctk

from core.i18n import t
from gui.pulse import blend
from gui.scale import face, px, tk_face
from gui.theme import legible, readable_text

if TYPE_CHECKING:
    from gui.choice import Choice

PAD = 16


def shorten(text: str, limit: int = 34) -> str:
    """Обрізає довгий підпис із «…» посередині, щоб було видно початок і кінець."""
    if len(text) <= limit:
        return text
    half = (limit - 1) // 2
    return f"{text[:half]}…{text[-half:]}"


def span(minutes: int) -> str:
    """Скільки це — людськими словами: «47 хв», «2 год 19 хв», «4 дн»."""
    minutes = max(0, minutes)
    hours, rest = divmod(minutes, 60)
    if hours == 0:
        return t("minutes_left_short", minutes=minutes)
    if hours >= 48:
        return t("days_left_short", days=hours // 24)
    if rest == 0 or hours >= 10:
        return t("hours_left_short", hours=hours)
    return t("hours_minutes_short", hours=hours, minutes=rest)


class Switch(ctk.CTkSwitch):
    """Тумблер, у якого колір повзунка залежить від стану.

    У CustomTkinter він один на обидва: світлий губився на білій картці, а
    темний читався як «вимкнено».
    """

    _knobs = ("#ffffff", "#ffffff")

    def configure(self, require_redraw: bool = False, **kwargs: Any) -> None:
        if "knob_on" in kwargs:
            self._knobs = (kwargs.pop("knob_on"), kwargs.pop("knob_off"))
            require_redraw = True
        super().configure(require_redraw=require_redraw, **kwargs)

    def _draw(self, no_color_updates: bool = False) -> None:
        # Бібліотека при перемиканні кольорів не оновлює — нам саме це й треба.
        self._button_color = self._knobs[0 if self._check_state else 1]
        self._button_hover_color = self._button_color
        super()._draw(no_color_updates=False)


class Scrollbar(ctk.CTkScrollbar):
    """Смуга, якої не видно, поки прокручувати нічого."""

    def _draw(self, no_color_updates: bool = False) -> None:
        super()._draw(no_color_updates)
        fits = self._start_value <= 0 and self._end_value >= 1
        self._canvas.itemconfigure("scrollbar_parts", state="hidden" if fits else "normal")


class WidgetsMixin:
    """Міксин базових віджетів для головного вікна GUI."""

    palette: dict[str, str]
    cards: dict[str, str]
    _painted: list[tuple[Any, dict[str, str]]]
    _choices: list[Choice]

    # ------------------------------------------------------------ кольори

    def _colour(self, key: str) -> str:
        """Ключ → колір. Похідні тони рахуються, а не лежать у палітрі.

        `accent_soft` — тло під обраним, `ok_soft` і решта `*_soft` — тло
        міток; додавання `_text` дає напис, який на такому тлі читається. Так
        набори кольорів і `theme.json` не мусять описувати ще десяток ключів.
        """
        if key == "on_accent":
            return readable_text(self.palette["accent"])
        if key == "accent_text":
            return legible(self.palette["accent"], self.cards["card"])
        if key.endswith("_soft_text"):
            name = key.removesuffix("_text")
            return legible(self.palette[name.removesuffix("_soft")], self._colour(name))
        if key.endswith("_soft"):
            return blend(self.palette[key.removesuffix("_soft")], self.cards["card"], .82)
        return self.palette.get(key) or self.cards[key]

    def _paint(self, widget: Any, **options: str) -> Any:
        """Пофарбувати віджет і запам'ятати, чим саме.

        Значення тут — не кольори, а ключі палітри: саме тому те саме
        оформлення вдається накласти вдруге, коли людина перемикає тему.
        """
        self._painted.append((widget, options))
        widget.configure(**{name: self._colour(key) for name, key in options.items()})
        return widget

    # ------------------------------------------------------------ картки

    def _panel(self, parent: tk.Misc) -> ctk.CTkFrame:
        """Порожня картка: заокруглена, з тонкою межею замість тіні."""
        return self._paint(
            ctk.CTkFrame(parent, corner_radius=12, border_width=1),
            fg_color="card", border_color="line",
        )

    def _card(self, parent: tk.Misc, title: str) -> ctk.CTkFrame:
        """Картка з підписом усередині.

        Підпис раніше стояв над карткою як `ttk.Label` і мав власне тло — на
        сторінці іншого тону за ним проступав прямокутник.
        """
        card = self._panel(parent)
        card.pack(fill="x")
        self._text(card, title, strong=True, colour="muted").pack(
            anchor="w", padx=PAD, pady=(PAD - 4, 0))
        return card

    def _block(
        self,
        parent: tk.Misc,
        title: str,
        *,
        top: int = 0,
        grow: bool = False,
    ) -> ctk.CTkFrame:
        """Картка з відступом зверху; повертає її нутрощі."""
        card = self._card(parent, title)
        card.pack(fill="both" if grow else "x", expand=grow, pady=(top, 0))
        inner = ctk.CTkFrame(card, fg_color="transparent")
        inner.pack(fill="both" if grow else "x", expand=grow, padx=PAD, pady=(8, PAD))
        return inner

    def _setting(self, parent: tk.Misc, title: str, hint: str = "") -> ctk.CTkFrame:
        """Рядок налаштування: назва з поясненням ліворуч, місце праворуч.

        Елемент керування кладе той, хто кличе: `grid(row=0, column=1)`.
        """
        card = self._panel(parent)
        card.pack(fill="x", pady=(0, 8))
        card.grid_columnconfigure(0, weight=1)
        words = ctk.CTkFrame(card, fg_color="transparent")
        words.grid(row=0, column=0, sticky="ew", padx=PAD, pady=10)
        self._text(words, title, strong=True).pack(anchor="w")
        if hint:
            self._hint(words, hint, wrap=480).pack(anchor="w")
        return card

    def _switch_row(self, parent: tk.Misc, title: str, variable: tk.Variable,
                    command: Any, hint: str = "") -> ctk.CTkSwitch:
        card = self._setting(parent, title, hint)
        switch = self._switch(card, "", variable, command)
        switch.configure(width=44)
        switch.grid(row=0, column=1, padx=(0, PAD))
        return switch

    # ------------------------------------------------------------ дрібне

    def _text(self, parent: tk.Misc, text: str = "", *,
              variable: tk.StringVar | None = None, size: int = 14,
              strong: bool = False, colour: str = "fg", wrap: int = 0,
              anchor: str = "w") -> ctk.CTkLabel:
        """Напис. `height=0` прибирає типові 28 px, які робили рядки рихлими."""
        extra: dict[str, Any] = {"textvariable": variable} if variable is not None else {}
        return self._paint(
            ctk.CTkLabel(parent, text=text, height=0, font=face(size, strong=strong),
                         anchor=anchor, justify="left", wraplength=wrap, **extra),
            text_color=colour,
        )

    def _hint(
        self,
        parent: tk.Misc,
        text: str,
        *,
        colour: str = "muted",
        wrap: int = 320,
    ) -> ctk.CTkLabel:
        """Мітка-пояснення. `wrap=0` — короткий підпис, який не переносять."""
        return self._text(parent, text, size=13, colour=colour, wrap=wrap)

    def _button(
        self,
        parent: tk.Misc,
        text: str,
        command: Any,
        *,
        accent: bool = False,
        quiet: bool = False,
        width: int = 0,
    ) -> ctk.CTkButton:
        """Кнопка. `accent` — головна дія, `quiet` — без тла, для другорядних."""
        button = ctk.CTkButton(
            parent, text=text, command=command, corner_radius=8, height=34,
            width=width, border_spacing=6, font=face(14, strong=True),
            border_width=0 if accent or quiet else 1,
        )
        if quiet:
            button.configure(fg_color="transparent")
            return self._paint(button, hover_color="hover", text_color="muted")
        return self._paint(
            button,
            fg_color="accent" if accent else "alt",
            hover_color="accent" if accent else "hover",
            text_color="on_accent" if accent else "fg",
            border_color="line",
        )

    def _switch(
        self,
        parent: tk.Misc,
        text: str,
        variable: tk.Variable,
        command: Any,
    ) -> ctk.CTkSwitch:
        """Тумблер замість галочки: увімкнено це чи ні, видно без вчитування.

        `onvalue`/`offvalue` задані явно: типово CustomTkinter пише в змінну
        одиницю й нуль, а тут скрізь `tk.BooleanVar` — і саме її читає
        `_misc_changed`.
        """
        return self._paint(
            Switch(
                parent,
                text=text,
                variable=variable,
                command=command,
                onvalue=True,
                offvalue=False,
                switch_width=44,
                switch_height=22,
                font=face(14),
            ),
            fg_color="line",
            progress_color="accent_soft",
            knob_on="accent_text",
            knob_off="muted",
            text_color="fg",
        )

    def _entry(
        self,
        parent: tk.Misc,
        variable: tk.StringVar | None = None,
        *,
        placeholder: str = "",
    ) -> ctk.CTkEntry:
        extra: dict[str, Any] = {}
        if variable is not None:
            extra["textvariable"] = variable
        if placeholder:
            # підказка сірим, поки поле порожнє: інакше незрозуміло, що буде,
            # якщо нічого не вписати
            extra["placeholder_text"] = placeholder
        return self._paint(
            ctk.CTkEntry(
                parent, corner_radius=8, height=34, border_width=1,
                font=face(14), **extra,
            ),
            fg_color="alt",
            border_color="line",
            text_color="fg",
            placeholder_text_color="muted",
        )

    def _menu(self, parent: tk.Misc, values: list[str], variable: tk.StringVar,
              command: Any, *, width: int = 200) -> ctk.CTkOptionMenu:
        """Випадний список."""
        return self._paint(
            ctk.CTkOptionMenu(
                parent, values=values, variable=variable, command=command,
                corner_radius=8, height=34, width=width, font=face(14),
                dropdown_font=face(14), dynamic_resizing=False,
            ),
            fg_color="alt",
            button_color="alt",
            button_hover_color="hover",
            text_color="fg",
            dropdown_fg_color="card",
            dropdown_text_color="fg",
            dropdown_hover_color="hover",
        )

    def _listbox(self, parent: tk.Misc, items: list[str]) -> tk.Listbox:
        """Список ігор. У CustomTkinter такого віджета немає, тому tk."""
        box = self._paint(
            tk.Listbox(parent, height=6, relief="flat", borderwidth=0,
                       activestyle="none", font=tk_face(14),
                       # Полів у Listbox немає; рамка кольору тла їх заміняє.
                       highlightthickness=px(8)),
            background="alt", foreground="fg",
            highlightbackground="alt", highlightcolor="alt",
            selectbackground="accent", selectforeground="on_accent",
        )
        for item in items:
            box.insert("end", item)
        return box

    def _list_row(self, parent: tk.Misc, add: Any, remove: Any) -> ctk.CTkEntry:
        """Поле вводу з «+» і «−» — однаковий рядок під списками ігор."""
        row = ctk.CTkFrame(parent, fg_color="transparent")
        row.pack(fill="x", pady=(8, 0))
        self._button(row, "−", remove, width=34).pack(side="right", padx=(6, 0))
        self._button(row, "+", add, width=34).pack(side="right", padx=(6, 0))
        entry = self._entry(row)
        entry.pack(side="left", fill="x", expand=True)
        entry.bind("<Return>", lambda _event: add())
        return entry

    def _scrollbar(self, parent: tk.Misc, command: Any, *,
                   ground: str = "card") -> ctk.CTkScrollbar:
        return self._paint(
            Scrollbar(parent, command=command, width=12),
            button_color="line",
            button_hover_color="muted",
            fg_color=ground,
        )

    def _inset(self) -> int:
        """Відступ прямокутного віджета від межі картки, щоб не зрізати кути."""
        return px(6)
