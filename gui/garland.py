"""Новорічна гірлянда вгорі вікна.

Картинками, а не фігурами `Canvas`: ті не згладжують країв, і тонкий дріт
виходив би драбинкою. Кадрів лише три, рахуємо їх раз на ширину вікна, а
мерехтіння — це підміна готової картинки двічі на секунду чи рідше.
"""
from __future__ import annotations

import tkinter as tk

from PIL import Image, ImageDraw, ImageFilter, ImageTk

from gui.pulse import blend
from gui.scale import px

# Кольори лампочок; яскраві на темному тлі й помітні на світлому.
BULBS = ("#ff5c5c", "#ffc145", "#3ecf7a", "#4da3ff", "#c07bff")
FRAMES = 3
FRAME_MS = 800
SMOOTH = 3
# Ширина однієї петлі дроту і скільки на ній лампочок.
LOOP = 132
PER_LOOP = 4


def sag(position: float, loop: float, depth: float) -> float:
    """Провисання дроту: нуль біля гвіздка, `depth` посередині петлі."""
    share = (position % loop) / loop
    return depth * 4 * share * (1 - share)


def picture(width: int, height: int, frame: int, *, background: str, wire: str,
            loop: float) -> Image.Image:
    """Один кадр: у кожному згасла своя третина лампочок."""
    big, tall = width * SMOOTH, height * SMOOTH
    loop *= SMOOTH
    top, depth, radius = tall * .10, tall * .36, tall * .13
    image = Image.new("RGB", (big, tall), background)
    line = [(x, top + sag(x, loop, depth)) for x in range(0, big + SMOOTH, SMOOTH)]
    bulbs = []
    step = loop / PER_LOOP
    for number in range(int(big / step) + 1):
        x = (number + .5) * step
        lit = number % FRAMES != frame
        bulbs.append((x, top + sag(x, loop, depth) + radius * 1.5,
                      BULBS[number % len(BULBS)], lit))
    glow = Image.new("L", image.size, 0)
    halo = image.copy()
    for x, y, colour, lit in bulbs:
        if lit:
            box = (x - radius * 2, y - radius * 2, x + radius * 2, y + radius * 2)
            ImageDraw.Draw(glow).ellipse(box, fill=110)
            ImageDraw.Draw(halo).rectangle((x - step / 2, 0, x + step / 2, tall), fill=colour)
    image.paste(halo, mask=glow.filter(ImageFilter.GaussianBlur(radius)))
    pen = ImageDraw.Draw(image)
    pen.line(line, fill=wire, width=SMOOTH)
    for x, y, colour, lit in bulbs:
        pen.rectangle((x - radius * .5, y - radius * 1.7, x + radius * .5, y - radius * .7),
                      fill=wire)
        pen.ellipse((x - radius, y - radius, x + radius, y + radius * 1.35),
                    fill=colour if lit else blend(colour, background, .6))
    return image.resize((width, height), Image.Resampling.LANCZOS)


class Garland(tk.Canvas):
    def __init__(self, parent: tk.Misc, *, background: str, wire: str) -> None:
        super().__init__(parent, height=px(30), highlightthickness=0, borderwidth=0,
                         background=background)
        self._back = background
        self._wire = wire
        self._frame = 0
        self._photos: list[ImageTk.PhotoImage] = []
        self._item = self.create_image(0, 0, anchor="nw")
        self._reshape_job: str | None = None
        self._job: str | None = self.after(FRAME_MS, self._tick)
        self.bind("<Configure>", lambda _event: self._later())

    def _later(self) -> None:
        # Поки вікно тягнуть за край, розмір міняється десятки разів.
        if self._reshape_job is not None:
            self.after_cancel(self._reshape_job)
        self._reshape_job = self.after(60, self._reshape)

    def _reshape(self) -> None:
        self._reshape_job = None
        width, height = self.winfo_width(), self.winfo_height()
        if width < 2 or height < 2:
            return
        self._photos = [
            ImageTk.PhotoImage(picture(width, height, frame, background=self._back,
                                       wire=self._wire, loop=px(LOOP)), master=self)
            for frame in range(FRAMES)
        ]
        self.itemconfigure(self._item, image=self._photos[self._frame])

    def _tick(self) -> None:
        self._frame = (self._frame + 1) % FRAMES
        if self._photos and self.winfo_viewable():
            self.itemconfigure(self._item, image=self._photos[self._frame])
        self._job = self.after(FRAME_MS, self._tick)

    def recolour(self, *, background: str, wire: str) -> None:
        self._back, self._wire = background, wire
        self.configure(background=background)
        self._later()

    def destroy(self) -> None:
        for job in (self._job, self._reshape_job):
            if job is not None:
                self.after_cancel(job)
        self._job = self._reshape_job = None
        super().destroy()
