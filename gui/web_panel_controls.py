"""Керування локальною панеллю й тимчасовим HTTPS-посиланням."""

from __future__ import annotations

import asyncio
import tkinter as tk
import webbrowser
from typing import TYPE_CHECKING

import customtkinter as ctk

from core.i18n import t
from core.web_panel import WebPanel
from gui.device_pairing import DevicePairingDialog

if TYPE_CHECKING:
    from gui.app import GUI


class WebPanelControls:
    def __init__(self, gui: GUI, parent: ctk.CTkFrame, panel: WebPanel) -> None:
        self.gui, self.panel = gui, panel
        self._closed = False
        self._error = ""
        self._task: asyncio.Task[None] | None = None
        self._after: str | None = None
        self._devices: DevicePairingDialog | None = None
        config = gui._twitch.settings.web_panel
        self.box = gui._block(parent, t("panel_title"), top=12)
        self.enabled = tk.BooleanVar(value=config["enabled"])
        self.lan = tk.BooleanVar(value=config["lan"])
        self.internet = tk.BooleanVar(value=config["internet"])
        for key, value in (
            ("panel_enabled", self.enabled),
            ("panel_lan", self.lan),
            ("panel_internet", self.internet),
        ):
            gui._switch(self.box, t(key), value, lambda: None).pack(anchor="w", pady=3)
        row = ctk.CTkFrame(self.box, fg_color="transparent")
        row.pack(fill="x", pady=(6, 0))
        gui._hint(row, t("panel_port")).pack(side="left")
        self.port = tk.StringVar(value=str(config["port"]))
        gui._entry(row, self.port).pack(side="right", fill="x", expand=True, padx=(12, 0))
        self.apply_button = gui._button(self.box, t("panel_apply"), self.apply)
        self.apply_button.pack(anchor="w", pady=(8, 0))
        gui._hint(self.box, t("panel_hint"), wrap=560).pack(fill="x", pady=(6, 0))
        self.url = tk.StringVar()
        self.code = tk.StringVar()
        url_entry = gui._entry(self.box, self.url)
        url_entry.configure(state="readonly")
        url_entry.pack(fill="x", pady=(6, 0))
        gui._hint(self.box, t("panel_code")).pack(anchor="w", pady=(6, 0))
        code_entry = gui._entry(self.box, self.code)
        code_entry.configure(show="•", state="readonly")
        code_entry.pack(fill="x")
        gui._button(self.box, t("panel_copy_code"), self.copy_code).pack(anchor="w", pady=(6, 0))
        gui._button(self.box, t("panel_open"), self.open).pack(anchor="w", pady=(6, 0))
        gui._button(self.box, t("device_title"), self.devices).pack(anchor="w", pady=(6, 0))
        self.status = gui._hint(self.box, "", wrap=560)
        self.status.pack(fill="x", pady=(6, 0))
        self.box.bind("<Destroy>", self._destroy, add=True)
        self._refresh()

    def _refresh(self) -> None:
        if self._closed:
            return
        self.url.set(self.panel.public_url or (self.panel.urls[-1] if self.panel.urls else ""))
        self.code.set(self.panel.code)
        busy = self._task is not None and not self._task.done()
        error = self._error or self.panel.error or self.panel.tunnel.error
        self.status.configure(
            text=t("panel_starting")
            if busy
            else t("panel_tunnel_error", error=error)
            if error and self.panel.running
            else t("panel_error", error=error)
            if error
            else t("panel_online")
            if self.panel.running
            else t("panel_stopped")
        )
        self.apply_button.configure(state="disabled" if busy else "normal")
        self._after = self.gui.root.after(1000, self._refresh)

    def apply(self) -> None:
        if self._task is not None and not self._task.done():
            return
        try:
            config = {
                "enabled": self.enabled.get(),
                "lan": self.lan.get(),
                "internet": self.internet.get(),
                "port": int(self.port.get()),
            }
            WebPanel.validate_config(config)
        except ValueError:
            self.status.configure(text=t("panel_bad_port"))
            return
        self._task = asyncio.create_task(self._configure(config))

    async def _configure(self, config) -> None:
        self._error = ""
        try:
            await self.panel.configure(config)
        except Exception as exc:
            self._error = f"{type(exc).__name__}: {exc}"
            if not self._closed:
                self.status.configure(text=t("panel_error", error=self._error))

    def copy_code(self) -> None:
        if self.panel.code:
            self.gui.root.clipboard_clear()
            self.gui.root.clipboard_append(self.panel.code)

    def devices(self) -> None:
        if self._devices is not None and self._devices.window.winfo_exists():
            self._devices.window.lift()
        else:
            self._devices = DevicePairingDialog(self.gui, self.panel)

    def open(self) -> None:
        address = self.panel.public_url or (self.panel.urls[0] if self.panel.urls else "")
        if address:
            webbrowser.open(address)

    def _destroy(self, event: tk.Event) -> None:
        if event.widget is not self.box:
            return
        self._closed = True
        if self._devices is not None and self._devices.window.winfo_exists():
            self._devices.close()
        if self._after is not None:
            self.gui.root.after_cancel(self._after)
        if self._task is not None:
            self._task.cancel()
