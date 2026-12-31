"""Головна смуга прогресу: одним кольором або веселкою, що тече вздовж неї.

`CTkProgressBar` має рівно один колір на всю смугу, тож «веселка» в ньому —
це смуга, яка вся разом повільно змінює відтінок. Щоб кольори справді
переливались, малюємо самі.

Картинкою, а не фігурами `Canvas`: ті не згладжують країв, і заокруглення
висотою в десяток пікселів виходило зубчастим. Веселку рахуємо один раз на
ширину, а кожен кадр лише вирізає з неї зсунутий шматок.
"""
from __future__ import annotations

import tkinter as tk
from typing import Any

from PIL import Image, ImageDraw, ImageTk

from gui.pulse import rainbow

# У скільки разів більшим малюємо контур, щоб зменшення згладило край.
SMOOTH = 4


def _pill(width: int, height: int, total: int) -> Image.Image:
    """Маска заокругленої смуги завширшки `width` на полотні `total`."""
    mask = Image.new("L", (total * SMOOTH, height * SMOOTH), 0)
    if width > 0:
        # Коротша за власну висоту смуга перетворилась би на риску.
        right = max(width, height) * SMOOTH - 1
        ImageDraw.Draw(mask).rounded_rectangle(
            (0, 0, right, height * SMOOTH - 1), radius=height * SMOOTH // 2, fill=255)
    return mask.resize((total, height), Image.Resampling.LANCZOS)


class FlowBar(tk.Canvas):
    """Смуга з тими самими `set` і `progress_color`, що й у CustomTkinter."""

    def __init__(self, parent: tk.Misc, *, height: int, background: str,
                 track: str, colour: str) -> None:
        super().__init__(parent, height=height, highlightthickness=0,
                         borderwidth=0, background=background)
        self._thickness = height
        self._back = background
        self._track = track
        self._colour = colour
        self._fraction = 0.0
        self._phase: float | None = None
        self._strip: Image.Image | None = None
        self._base: Image.Image | None = None
        self._mask: Image.Image | None = None
        self._photo: ImageTk.PhotoImage | None = None
        self._item = self.create_image(0, 0, anchor="nw")
        self.bind("<Configure>", lambda _event: self._reshape())

    # ------------------------------------------------------------ керування

    def set(self, fraction: float) -> None:
        self._fraction = max(0.0, min(1.0, fraction))
        self._mask = None
        self._draw()

    def flow(self, phase: float) -> None:
        """Кадр веселки. Поки вікно в треї, малювати нема для кого."""
        self._phase = phase % 1.0
        if self.winfo_viewable():
            self._draw()

    def configure(self, cnf: Any = None, **options: Any) -> Any:
        """Додає до `Canvas` кольори смуги: `progress_color` і `track`."""
        mine = False
        if "progress_color" in options:
            self._colour = options.pop("progress_color")
            # Колір стану й веселка — взаємовиключні: заданий колір її гасить.
            self._phase = None
            mine = True
        if "track" in options:
            self._track = options.pop("track")
            self._base = None
            mine = True
        if "background" in options:
            self._back = options["background"]
            self._base = None
            mine = True
        result = super().configure(cnf, **options) if cnf or options or not mine else None
        if mine:
            self._draw()
        return result

    config = configure

    # ------------------------------------------------------------ малювання

    def _reshape(self) -> None:
        self._base = self._mask = self._strip = self._photo = None
        self._draw()

    def _draw(self) -> None:
        width, height = self.winfo_width(), self._thickness
        if width <= height:
            return  # ще не показана: Tk віддає ширину 1
        if self._base is None:
            self._base = Image.new("RGB", (width, height), self._back)
            self._base.paste(self._track, (0, 0), _pill(width, height, width))
        if self._mask is None:
            self._mask = _pill(round(width * self._fraction), height, width)
        frame = self._base.copy()
        if self._phase is None:
            frame.paste(self._colour, (0, 0), self._mask)
        else:
            frame.paste(self._rainbow(width, height), (0, 0), self._mask)
        if self._photo is None:
            self._photo = ImageTk.PhotoImage(frame)
            self.itemconfigure(self._item, image=self._photo)
        else:
            self._photo.paste(frame)

    def _rainbow(self, width: int, height: int) -> Image.Image:
        """Шматок веселки, зсунутий на поточну фазу.

        Стрічка вдвічі довша за смугу й замкнена: другий оберт повторює
        перший, тож зсув ніколи не доходить до краю.
        """
        if self._strip is None:
            line = Image.new("RGB", (width * 2, 1))
            line.putdata([
                tuple(int(shade[i:i + 2], 16) for i in (1, 3, 5))
                for shade in (rainbow(x / width) for x in range(width * 2))
            ])
            self._strip = line.resize((width * 2, height))
        # Рухаємось праворуч — туди ж, куди росте прогрес.
        start = round((1.0 - (self._phase or 0.0)) * width) % width
        return self._strip.crop((start, 0, start + width, height))
