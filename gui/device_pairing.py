"""Прив’язування телефона та відкликання його доступу з локального вікна."""

from __future__ import annotations

import tkinter as tk
from typing import TYPE_CHECKING

import customtkinter as ctk

from core.i18n import t
from core.web_panel import WebPanel

if TYPE_CHECKING:
    from gui.app import GUI


class DevicePairingDialog:
    def __init__(self, gui: GUI, panel: WebPanel) -> None:
        self.gui, self.panel = gui, panel
        self.window = gui._paint(ctk.CTkToplevel(gui.root), fg_color="page")
        self.window.title(t("device_title"))
        self.window.geometry("600x520")
        self.window.minsize(440, 460)
        self.window.transient(gui.root)
        self._after: str | None = None
        self._rows: tuple[str, ...] | None = None
        body = ctk.CTkFrame(self.window, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=20, pady=16)
        gui._hint(body, t("device_hint"), wrap=530).pack(fill="x", pady=(0, 12))
        self.code = tk.StringVar()
        entry = gui._entry(body, self.code)
        entry.configure(state="readonly")
        entry.pack(fill="x")
        actions = ctk.CTkFrame(body, fg_color="transparent")
        actions.pack(fill="x", pady=10)
        gui._button(actions, t("device_new"), self.new_invite).pack(side="left")
        self.copy_button = gui._button(actions, t("panel_copy_code"), self.copy)
        self.copy_button.pack(side="left", padx=(10, 0))
        self.status = gui._hint(body, "", wrap=530)
        self.status.pack(fill="x", pady=(0, 12))
        gui._hint(body, t("device_list")).pack(anchor="w", pady=(4, 8))
        self.list = gui._paint(
            ctk.CTkScrollableFrame(body, corner_radius=12, border_width=1),
            fg_color="card", border_color="line", scrollbar_fg_color="card",
            scrollbar_button_color="line", scrollbar_button_hover_color="muted")
        self.list.pack(fill="both", expand=True)
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.window.bind("<Destroy>", self._destroy, add=True)
        self._tick()

    def new_invite(self) -> None:
        try:
            self.code.set(self.panel.invite_device())
            self.status.configure(text=t("device_expires", seconds=300))
        except Exception as exc:
            self.code.set("")
            self.status.configure(text=t("device_error", error=type(exc).__name__))

    def copy(self) -> None:
        if self.code.get() and self.panel.devices.invitation_seconds(self.code.get()):
            self.window.clipboard_clear()
            self.window.clipboard_append(self.code.get())

    def revoke(self, identity: str) -> None:
        try:
            self.panel.revoke_device(identity)
            self.status.configure(text=t("device_revoked"))
        except Exception as exc:
            self.status.configure(text=t("device_error", error=type(exc).__name__))

    def _tick(self) -> None:
        if self._after is not None:
            self.window.after_cancel(self._after)
            self._after = None
        seconds = self.panel.devices.invitation_seconds(self.code.get())
        self.copy_button.configure(state="normal" if seconds else "disabled")
        if self.code.get():
            self.status.configure(text=t("device_expires", seconds=seconds)
                                  if seconds else t("device_expired"))
            if not seconds:
                self.code.set("")
        try:
            devices = self.panel.devices.list_devices()
            rows = tuple(row["id"] for row in devices)
            if rows != self._rows:
                for child in self.list.winfo_children():
                    child.destroy()
                if not devices:
                    self.gui._hint(self.list, t("device_none")).pack(anchor="w")
                for device in devices:
                    row = ctk.CTkFrame(self.list, fg_color="transparent")
                    row.pack(fill="x", pady=5)
                    self.gui._hint(row, device["name"], wrap=300).pack(side="left")
                    self.gui._button(row, t("device_revoke"),
                                     lambda identity=device["id"]: self.revoke(identity)).pack(
                                         side="right")
                self._rows = rows
        except Exception as exc:
            self.status.configure(text=t("device_error", error=type(exc).__name__))
        self._after = self.window.after(1000, self._tick)

    def close(self) -> None:
        self.panel.devices.cancel_invite(self.code.get())
        self.window.destroy()

    def _destroy(self, event: tk.Event) -> None:
        if event.widget is self.window:
            if self._after is not None:
                self.window.after_cancel(self._after)
                self._after = None
            self.panel.devices.cancel_invite(self.code.get())
