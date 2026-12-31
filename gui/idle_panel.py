"""Вибрані канали для перегляду, коли жоден дроп зараз не фармиться."""

from __future__ import annotations

import tkinter as tk
from typing import TYPE_CHECKING

import customtkinter as ctk

from core.events import Command, CommandType
from core.i18n import t
from core.idle import normalize_channels
from gui.scale import face

if TYPE_CHECKING:
    from gui.app import GUI


class IdlePanel:
    def __init__(self, gui: GUI, parent: ctk.CTkFrame) -> None:
        self.gui = gui
        config = gui._twitch.settings
        box = gui._block(parent, t("idle_title"), top=12)
        self.enabled = tk.BooleanVar(value=config.idle_enabled)
        gui._switch(box, t("idle_enabled"), self.enabled, lambda: None).pack(anchor="w")
        gui._hint(box, t("idle_hint"), wrap=560).pack(fill="x", pady=(6, 0))
        self.channels = gui._paint(
            ctk.CTkTextbox(box, height=90, wrap="word", font=face(14)),
            fg_color="alt", text_color="fg"
        )
        self.channels.pack(fill="x", pady=(6, 0))
        self.channels.insert("1.0", "\n".join(config.idle_channels))
        self.message = gui._hint(box, "", wrap=560)
        self.message.pack(fill="x", pady=(6, 0))
        gui._button(box, t("idle_save"), self.apply).pack(anchor="w")

    def apply(self) -> None:
        try:
            channels = normalize_channels(self.channels.get("1.0", "end"))
            if self.enabled.get() and not channels:
                raise ValueError("empty")
        except ValueError:
            self.message.configure(text=t("idle_error"))
            return
        settings = self.gui._twitch.settings
        settings.idle_enabled = self.enabled.get()
        settings.idle_channels = channels
        settings.save()
        self.gui._twitch.control.send(Command(CommandType.IDLE_CHANGED))
        self.message.configure(text=t("idle_saved"))
