"""Вибір одного з кількох і сторінки, які ним перемикають.

Той самий віджет стоїть у навігації, фільтрах інвентаря, розділах налаштувань
і режимі фарму. Раніше на кожне з цих місць був свій: `CTkTabview`,
`ttk.Radiobutton`, `CTkRadioButton` — і жоден не був схожий на інший.
"""
from __future__ import annotations

import tkinter as tk
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING

import customtkinter as ctk

from gui.scale import face

if TYPE_CHECKING:
    from gui.widgets import WidgetsMixin


class Choice(ctk.CTkFrame):
    """Ряд кнопок, де обрана рівно одна. Значення живе в `tk.StringVar`."""

    def __init__(self, gui: WidgetsMixin, parent: tk.Misc,
                 options: Sequence[tuple[str, str]], variable: tk.StringVar,
                 command: Callable[[], None] | None = None, *,
                 bold: bool = False, quiet: bool = False, columns: int = 0, size: int = 14,
                 height: int = 32, gap: int = 6) -> None:
        """`bold` — обране залите акцентом (навігація), інакше — лише підсвічене;
        `quiet` — без рамок (довгий стовпчик рамок перетягує увагу на себе).

        `columns=0` ставить усе в один ряд; інакше кнопки лягають сіткою
        однакової ширини.
        """
        super().__init__(parent, fg_color="transparent")
        self._gui, self._variable, self._command = gui, variable, command
        self._bold, self._quiet, self._columns, self._gap = bold, quiet, columns, gap
        self.buttons: dict[str, ctk.CTkButton] = {}
        for value, label in options:
            self.buttons[value] = ctk.CTkButton(
                self, text=label, height=height, width=0, corner_radius=8,
                border_spacing=6, anchor="w" if columns else "center",
                font=face(size, strong=True),
                command=lambda chosen=value: self._pick(chosen),
            )
        self.show(list(self.buttons))
        self._trace = variable.trace_add("write", lambda *_: self.repaint())
        gui._choices.append(self)
        self.repaint()

    def show(self, values: Sequence[str]) -> None:
        """Лишає на екрані тільки ці кнопки, у заданому порядку."""
        for button in self.buttons.values():
            button.grid_forget()
        columns = self._columns or max(1, len(values))
        for index, value in enumerate(values):
            row, column = divmod(index, columns)
            self.buttons[value].grid(
                row=row, column=column, sticky="ew",
                padx=(self._gap if column else 0, 0), pady=(self._gap if row else 0, 0))
        if self._columns:
            for column in range(columns):
                self.grid_columnconfigure(column, weight=1, uniform="choice")

    def rename(self, value: str, label: str) -> None:
        self.buttons[value].configure(text=label)

    def _pick(self, value: str) -> None:
        self._variable.set(value)
        if self._command is not None:
            self._command()

    def repaint(self) -> None:
        colour = self._gui._colour
        chosen = self._variable.get()
        for value, button in self.buttons.items():
            on = value == chosen
            if self._bold:
                button.configure(
                    fg_color=colour("accent") if on else "transparent",
                    hover_color=colour("accent" if on else "hover"),
                    text_color=colour("on_accent" if on else "muted"))
            else:
                button.configure(
                    fg_color=colour("accent_soft") if on else "transparent",
                    hover_color=colour("accent_soft" if on else "hover"),
                    text_color=colour("accent_soft_text" if on else "muted"),
                    border_width=0 if self._quiet else 1,
                    border_color=colour("accent" if on else "line"))

    def destroy(self) -> None:
        # Змінна переживає віджет: без цього її зміна кликала б знищені кнопки.
        self._variable.trace_remove("write", self._trace)
        if self in self._gui._choices:
            self._gui._choices.remove(self)
        super().destroy()


class Pages:
    """Чотири екрани вікна: `add` створює сторінку, `set` показує."""

    def __init__(self, gui: WidgetsMixin, parent: tk.Misc) -> None:
        self._gui = gui
        self._parent = parent
        self.current = tk.StringVar(master=parent)
        self.frames: dict[str, ctk.CTkFrame] = {}

    def add(self, title: str) -> ctk.CTkFrame:
        frame = self._gui._paint(
            ctk.CTkFrame(self._parent, corner_radius=0), fg_color="page")
        self.frames[title] = frame
        return frame

    def navigation(self, parent: tk.Misc) -> ctk.CTkFrame:
        """Смуга з назвами сторінок. Кликати, коли всі сторінки вже додано."""
        bar = self._gui._paint(
            ctk.CTkFrame(parent, corner_radius=12, border_width=1),
            fg_color="card", border_color="line")
        Choice(self._gui, bar, [(name, name) for name in self.frames], self.current,
               self._show, bold=True, size=15, height=36, gap=4).pack(padx=5, pady=5)
        self.set(next(iter(self.frames)))
        return bar

    def set(self, title: str) -> None:
        self.current.set(title)
        self._show()

    def _show(self) -> None:
        for name, frame in self.frames.items():
            if name != self.current.get():
                frame.pack_forget()
        self.frames[self.current.get()].pack(fill="both", expand=True)
