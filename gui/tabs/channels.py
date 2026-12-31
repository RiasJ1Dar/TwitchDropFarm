"""Вкладка «Канали»: список доступних стрімів та їхній статус."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import TYPE_CHECKING, Any, Literal

import customtkinter as ctk

from core.events import ChannelSnapshot, ChannelsUpdated, CommandType
from core.i18n import t
from gui.scale import px, tk_face
from gui.widgets import PAD

if TYPE_CHECKING:
    from gui.choice import Pages


def matches(channel: ChannelSnapshot, wanted: str) -> bool:
    """Чи підходить канал під пошук — за назвою або грою."""
    wanted = wanted.strip().casefold()
    return wanted in channel.name.casefold() or wanted in (channel.game or "").casefold()


class ChannelsTabMixin:
    """Міксин побудови та керування вкладкою «Канали»."""

    channel_tree: ttk.Treeview
    channel_filter: tk.StringVar
    _last_channels: ChannelsUpdated | None
    _watching_name: str

    if TYPE_CHECKING:
        def _panel(self, parent: tk.Misc) -> ctk.CTkFrame: ...
        def _entry(self, parent: tk.Misc, variable: tk.StringVar | None = None, *,
                   placeholder: str = "") -> ctk.CTkEntry: ...
        def _hint(self, parent: tk.Misc, text: str, *, colour: str = "muted",
                  wrap: int = 320) -> ctk.CTkLabel: ...
        def _scrollbar(self, parent: tk.Misc, command: Any) -> ctk.CTkScrollbar: ...
        def _colour(self, key: str) -> str: ...
        def _inset(self) -> int: ...
        def _send(self, kind: CommandType, argument: str = "") -> None: ...

    def _build_channels_tab(self, tabs: Pages) -> None:
        page = tabs.add(t("tab_channels"))
        bar = ctk.CTkFrame(page, fg_color="transparent")
        bar.pack(fill="x", pady=(0, 12))
        # Підказка в самому полі не працює разом зі змінною (CustomTkinter
        # показує щось одне), тому шукаємо за подією клавіатури.
        entry = self._entry(bar, placeholder=t("search_channels"))
        entry.configure(width=280)
        entry.pack(side="left")
        self.channel_filter = tk.StringVar()

        def search(_event: object = None) -> None:
            self.channel_filter.set(entry.get())
            self._show_channel_rows()

        entry.bind("<KeyRelease>", search)
        self._hint(bar, t("channels_hint"), wrap=0).pack(side="left", padx=PAD)

        self._last_channels = None
        self.channel_tree = self._table(page, ("name", "game", "viewers", "gap", "status"))
        for column, title, width in (
            ("name", t("col_channel"), 220),
            ("game", t("col_game"), 280),
            ("viewers", t("col_viewers"), 110),
            ("gap", "", 24),
            ("status", t("col_status"), 180),
        ):
            side: Literal["e", "w"] = "e" if column == "viewers" else "w"
            self.channel_tree.heading(column, text=title, anchor=side)
            self.channel_tree.column(column, width=px(width), anchor=side)
        self.channel_tree.bind("<Double-1>", self._on_channel_activate)
        self.channel_tree.bind("<Return>", self._on_channel_activate)

    def _table(self, parent: tk.Misc, columns: tuple[str, ...], *,
               tree: bool = False) -> ttk.Treeview:
        """Таблиця в заокругленій картці.

        Лишається ttk: `Treeview` на 198 рядках малюється 53 мс, а такий самий
        список із CustomTkinter — 3026 мс. Кути в неї прямі, тож вона стоїть із
        відступом від межі картки — інакше зрізала б заокруглення.
        """
        card = self._panel(parent)
        card.pack(fill="both", expand=True)
        table = ttk.Treeview(card, columns=columns, style="Table.Treeview",
                             show="tree headings" if tree else "headings")
        scroll = self._scrollbar(card, table.yview)
        table.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y", padx=(2, 6), pady=8)
        table.pack(fill="both", expand=True, padx=(self._inset(), 0), pady=self._inset())
        return table

    def _on_channel_activate(self, _event: tk.Event) -> None:
        selection = self.channel_tree.selection()
        if selection:
            self._send(CommandType.SWITCH, self.channel_tree.item(selection[0], "values")[0])

    def _render_channels(self, event: ChannelsUpdated) -> None:
        self._last_channels = event
        self._show_channel_rows()

    def _show_channel_rows(self) -> None:
        if self._last_channels is None:
            return
        tree = self.channel_tree
        selected = tree.selection()
        keep = tree.item(selected[0], "values")[0] if selected else None
        tree.delete(*tree.get_children())
        # Кольори ставимо щоразу: тема могла змінитись від минулого разу.
        tree.tag_configure("off", foreground=self._colour("muted"))
        tree.tag_configure("now", foreground=self._colour("accent_text"),
                           font=tk_face(14, strong=True))
        wanted = self.channel_filter.get()
        for channel in self._last_channels.channels:
            if not matches(channel, wanted):
                continue
            if channel.online:
                state = "●  " + (t("ch_online_drops") if channel.drops_enabled
                                 else t("ch_online"))
            else:
                state = "○  " + t("ch_offline")
            tag = ("now" if channel.name == self._watching_name
                   else "" if channel.online else "off")
            row = tree.insert(
                "", "end", tags=(tag,) if tag else (),
                values=(channel.name, channel.game or "—",
                        f"{channel.viewers:,}".replace(",", " ")
                        if channel.online else "—", "", state),
            )
            if keep == channel.name:
                tree.selection_set(row)
