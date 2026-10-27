"""Тимчасовий HTTPS-тунель; життєвий цикл помічника належить веб-панелі."""

from __future__ import annotations

import asyncio
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

from core.config import APP_DIR


def helper_path() -> Path:
    root = Path(getattr(sys, "_MEIPASS", APP_DIR))
    return root / "vendor" / ("cloudflared.exe" if sys.platform == "win32" else "cloudflared")


class QuickTunnel:
    def __init__(self, changed: Callable[[], None] = lambda: None) -> None:
        self.url = ""
        self.error = ""
        self.process: asyncio.subprocess.Process | None = None
        self._reader: asyncio.Task[None] | None = None
        self._ready = asyncio.Event()
        self._changed = changed
        self._job = None

    async def start(self, port: int) -> str:
        await self.stop()
        binary = helper_path()
        if not binary.is_file():
            raise FileNotFoundError("Немає перевіреного cloudflared у збірці")
        self.error = ""
        self._ready.clear()
        self.process = await asyncio.create_subprocess_exec(
            str(binary),
            "tunnel",
            "--no-autoupdate",
            "--url",
            f"http://127.0.0.1:{port}",
            "--protocol",
            "http2",
            "--metrics",
            "127.0.0.1:0",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
        if sys.platform == "win32":
            # Job вб'є помічника навіть при аварійному завершенні майнера.
            import win32api
            import win32con
            import win32job

            try:
                self._job = win32job.CreateJobObject(None, "")
                info = win32job.QueryInformationJobObject(
                    self._job, win32job.JobObjectExtendedLimitInformation
                )
                info["BasicLimitInformation"]["LimitFlags"] = (
                    win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
                )
                win32job.SetInformationJobObject(
                    self._job, win32job.JobObjectExtendedLimitInformation, info
                )
                handle = win32api.OpenProcess(
                    win32con.PROCESS_SET_QUOTA | win32con.PROCESS_TERMINATE, False, self.process.pid
                )
                try:
                    win32job.AssignProcessToJobObject(self._job, handle)
                finally:
                    handle.Close()
            except Exception:
                await self.stop()
                raise
        self._reader = asyncio.create_task(self._read_output())
        try:
            await asyncio.wait_for(self._ready.wait(), timeout=60)
            if self.error:
                raise RuntimeError(self.error)
            return self.url
        except BaseException:
            await self.stop()
            raise

    async def _read_output(self) -> None:
        process = self.process
        if process is None or process.stdout is None:
            raise RuntimeError("Немає каналу відповіді cloudflared")
        announced = ""
        detail = ""
        async for raw in process.stdout:
            line = raw.decode("utf-8", errors="replace")
            if "failed to request quick Tunnel:" in line:
                detail = line.strip()[:400]
            found = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com", line)
            if found:
                announced = found.group()
            if announced and "Registered tunnel connection" in line:
                self.url = announced
                self._ready.set()
                self._changed()
        code = await process.wait()
        self.error = detail or f"cloudflared завершився (код {code})"
        self.url = ""
        self._ready.set()
        self._changed()

    async def stop(self) -> None:
        process, self.process = self.process, None
        if process is not None and process.returncode is None:
            process.terminate()
            try:
                await asyncio.wait_for(process.wait(), 5)
            except asyncio.TimeoutError:
                process.kill()
                await process.wait()
        task, self._reader = self._reader, None
        if task is not None:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        if self._job is not None:
            self._job.Close()
            self._job = None
        self.url = ""
