"""Редактор розкладу; чернетка не змінює фарм до застосування."""

from __future__ import annotations

import tkinter as tk
from datetime import datetime
from typing import TYPE_CHECKING

import customtkinter as ctk

from core.events import Command, CommandType
from core.i18n import t
from core.schedule import FarmSchedule
from core.settings import ScheduleConfig

if TYPE_CHECKING:
    from gui.app import GUI


class SchedulePanel:
    def __init__(self, gui: GUI, parent: ctk.CTkFrame) -> None:
        self.gui = gui
        config = gui._twitch.settings.farm_schedule
        try:
            FarmSchedule.from_config(config)
            invalid = False
        except (ValueError, TypeError, AttributeError):
            invalid = True
        # Навіть зіпсований JSON має залишити доступ до виправлення розкладу.
        if not isinstance(config, dict):
            config = {}
        box = gui._block(parent, t("schedule_title"), top=12)
        self.enabled = tk.BooleanVar(value=bool(config.get("enabled", False)))
        gui._switch(box, t("schedule_enabled"), self.enabled, lambda: None).pack(anchor="w")
        row = ctk.CTkFrame(box, fg_color="transparent")
        row.pack(fill="x", pady=(8, 0))
        self.days = []
        for day, key in enumerate(("mon", "tue", "wed", "thu", "fri", "sat", "sun")):
            stored_days = config.get("days", [])
            value = tk.BooleanVar(value=isinstance(stored_days, list) and day in stored_days)
            self.days.append(value)
            gui._paint(
                ctk.CTkCheckBox(
                    row,
                    text=t("weekday_" + key),
                    variable=value,
                    width=34,
                    checkbox_width=14,
                    checkbox_height=14,
                    height=28,
                    font=("Segoe UI", 11),
                ),
                text_color="fg",
                fg_color="accent",
                hover_color="hover",
                border_color="line",
            ).pack(side="left", padx=(0, 3))
        self.start = tk.StringVar(value=str(config.get("start", "08:00")))
        self.end = tk.StringVar(value=str(config.get("end", "23:00")))
        for label, variable in (("schedule_start", self.start), ("schedule_end", self.end)):
            time_row = ctk.CTkFrame(box, fg_color="transparent")
            time_row.pack(fill="x", pady=(6, 0))
            gui._hint(time_row, t(label), colour="fg").pack(side="left")
            entry = gui._paint(
                ctk.CTkEntry(time_row, textvariable=variable, width=85),
                fg_color="alt",
                text_color="fg",
                border_color="line",
            )
            entry.pack(side="right")
            entry.bind("<FocusOut>", lambda _event: self.validate())
            entry.bind("<Return>", lambda _event: self.apply())
        zone = datetime.now().astimezone().tzname() or ""
        gui._hint(box, t("schedule_hint", zone=zone), wrap=270).pack(fill="x", pady=(6, 0))
        self.message = gui._hint(box, t("schedule_invalid") if invalid else "", wrap=270)
        self.message.pack(fill="x", pady=(6, 0))
        gui._button(box, t("schedule_save"), self.apply).pack(anchor="w", pady=(6, 0))

    def draft(self) -> ScheduleConfig:
        return {
            "enabled": self.enabled.get(),
            "days": [day for day, value in enumerate(self.days) if value.get()],
            "start": self.start.get().strip(),
            "end": self.end.get().strip(),
        }

    def validate(self) -> bool:
        try:
            FarmSchedule.from_config(self.draft())
        except ValueError as exc:
            key = "schedule_days_error" if str(exc) == "days" else "schedule_time_error"
            self.message.configure(text=t(key))
            return False
        self.message.configure(text="")
        return True

    def apply(self) -> None:
        if not self.validate():
            return
        self.gui._twitch.settings.farm_schedule = self.draft()
        self.gui._twitch.settings.save()
        self.gui._twitch.control.send(Command(CommandType.SCHEDULE_CHANGED))
        self.message.configure(text=t("schedule_saved"))
