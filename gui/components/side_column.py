"""Права бічна колонка: що заберемо найближчим часом і що ось-ось згорить."""
from __future__ import annotations

import tkinter as tk
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

import customtkinter as ctk

from core.i18n import t
from gui.widgets import PAD, shorten, span

if TYPE_CHECKING:
    from core.events import InventoryUpdated

# Скільки рядків у кожній картці. Більше не має сенсу: це не інвентар, а
# підказка «що трапиться найближчим часом», і обидві мають влізти без прокрутки.
SOON_LIMIT = 4


class SideColumnMixin:
    """Міксин правої бічної колонки."""

    SOON_LIMIT: int = SOON_LIMIT

    _last_inventory: InventoryUpdated | None
    soon_rows: ctk.CTkFrame
    ending_rows: ctk.CTkFrame

    if TYPE_CHECKING:
        def _block(self, parent: tk.Misc, title: str, *, top: int = 0) -> ctk.CTkFrame: ...
        def _hint(self, parent: tk.Misc, text: str, *, colour: str = "muted",
                  wrap: int = 320) -> ctk.CTkLabel: ...
        _text: Any
        def _colour(self, key: str) -> str: ...

    def _build_side_column(self, side: tk.Misc) -> None:
        """Обидві картки живляться зрізом інвентаря, який вікно й так отримує
        (`InventoryUpdated`), — жодного нового запиту до Twitch.
        """
        self.soon_rows = self._block(side, t("soon_title"))
        self.ending_rows = self._block(side, t("ending_title"), top=PAD)
        self._render_side()

    def _side_row(self, parent: tk.Misc, title: str, note: str) -> ctk.CTkFrame:
        """Два рядки ліворуч; праворуч місце під число."""
        line = ctk.CTkFrame(parent, fg_color="transparent")
        line.pack(fill="x", pady=(8, 0))
        line.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(line, text=shorten(title, 26), height=0, anchor="w",
                     font=self._strong_face(14), text_color=self._colour("fg")).grid(
            row=0, column=0, sticky="ew")
        ctk.CTkLabel(line, text=shorten(note, 34), height=0, anchor="w",
                     font=self._plain_face(12), text_color=self._colour("muted")).grid(
            row=1, column=0, sticky="ew")
        return line

    @staticmethod
    def _strong_face(size: int) -> tuple[str, int, str]:
        from gui.scale import face
        return face(size, strong=True)

    @staticmethod
    def _plain_face(size: int) -> tuple[str, int, str]:
        from gui.scale import face
        return face(size)

    def _render_side(self) -> None:
        """Перемальовує обидві картки правої колонки.

        Віджети тут живуть до наступного зрізу інвентаря, тому фарбуються
        напряму, а не через `_paint`: той тримав би посилання на знищені.
        """
        rows = getattr(self, "soon_rows", None)
        ends = getattr(self, "ending_rows", None)
        if rows is None or ends is None:
            return
        for child in (*rows.winfo_children(), *ends.winfo_children()):
            child.destroy()
        snapshot = self._last_inventory
        campaigns = snapshot.campaigns if snapshot is not None else ()

        # ---- що ось-ось заберемо: дропи з початим прогресом, найближчі перші
        started = [
            (drop, campaign)
            for campaign in campaigns if campaign.active
            for drop in campaign.drops
            if not drop.claimed and drop.required_minutes > 0
            and drop.current_minutes > 0
        ]
        started.sort(key=lambda pair: pair[0].required_minutes - pair[0].current_minutes)
        if not started:
            self._empty(rows)
        for drop, campaign in started[:self.SOON_LIMIT]:
            left = drop.required_minutes - drop.current_minutes
            line = self._side_row(rows, drop.name, campaign.game)
            ctk.CTkLabel(line, text=span(left), height=0, font=self._strong_face(14),
                         text_color=self._colour("ok" if left <= 30 else "fg")).grid(
                row=0, column=1, sticky="e", padx=(8, 0))
            bar = ctk.CTkProgressBar(
                line, height=4, corner_radius=2, border_width=0,
                progress_color=self._colour("accent"), fg_color=self._colour("line"))
            bar.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(6, 2))
            bar.set(min(1.0, drop.current_minutes / drop.required_minutes))

        # ---- що ось-ось згорить: активні кампанії за часом до кінця
        now = datetime.now(timezone.utc)
        # ⚠️ `c.linked` тут обов'язковий. Без нього картка показувала кампанії,
        # до яких не прив'язаний ігровий акаунт, — програма їх не фармить і
        # ніколи не візьме, а список читався як «ось що ми робимо». 06.09 туди
        # потрапили Albion Online, Black Desert, Out of the Park Baseball, і
        # людина слушно спитала, чому фармиться те, до чого вона не підключена.
        alive = sorted(
            (c for c in campaigns
             if c.active and c.linked and c.claimed_drops < c.total_drops
             and c.ends_at > now),
            key=lambda c: c.ends_at,
        )
        if not alive:
            self._empty(ends)
        for campaign in alive[:self.SOON_LIMIT]:
            minutes = int((campaign.ends_at - now).total_seconds() // 60)
            line = self._side_row(ends, campaign.game, campaign.name)
            # менше доби — попередження: встигнути вже може не вийти
            hot = minutes < 24 * 60
            ctk.CTkLabel(
                line, text=span(minutes), height=26, corner_radius=13,
                font=self._strong_face(13),
                fg_color=self._colour("warn_soft" if hot else "alt"),
                text_color=self._colour("warn_soft_text" if hot else "muted"),
            ).grid(row=0, column=1, rowspan=2, sticky="e", padx=(8, 0))

    def _empty(self, parent: tk.Misc) -> None:
        ctk.CTkLabel(parent, text=t("soon_empty"), height=0, anchor="w",
                     font=self._plain_face(14), text_color=self._colour("muted")).pack(
            anchor="w", pady=(4, 0))
