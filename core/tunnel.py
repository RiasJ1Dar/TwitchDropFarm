"""HTTPS через tunnl.gg: один SSH-процес, повторне підключення й перевірка host key."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from time import monotonic
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from core.config import STATE_DIR

log = logging.getLogger("TwitchDrops")
HOST = "proxy.tunnl.gg"
# Так сервіс відмовляє ключу, не зареєстрованому в акаунті tunnl.gg (з 01.12.2026).
REFUSED = "remote port forwarding failed"


def public_tunnel_url(value: object) -> str:
    if not isinstance(value, str):
        return ""
    try:
        url = urlsplit(value)
        host = url.hostname or ""
        valid = (
            url.scheme == "https"
            and url.port in (None, 443)
            and url.username is None
            and url.password is None
            and url.path in ("", "/")
            and not url.query
            and not url.fragment
            and re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.tunnl\.gg", host)
        )
    except ValueError:
        return ""
    return "https://" + host if valid else ""


def tunnel_announcement(line: str) -> str:
    """Банери й рекламні URL не є повідомленням про виданий тунель."""
    try:
        event = json.loads(line)
    except ValueError:
        return ""
    if not isinstance(event, dict) or event.get("event") != "tunnel":
        return ""
    return public_tunnel_url(event.get("url"))


def ssh_path() -> str:
    if sys.platform == "win32":
        native = Path(os.environ.get("SYSTEMROOT", "C:/Windows")) / "System32/OpenSSH/ssh.exe"
        if native.is_file():
            return str(native)
    binary = shutil.which("ssh")
    if binary is None:
        raise FileNotFoundError("OpenSSH client (ssh) не знайдено")
    return binary


class QuickTunnel:
    def __init__(
        self, changed: Callable[[], None] = lambda: None, *, state_dir: Path = STATE_DIR
    ) -> None:
        self.url = ""
        self.error = ""
        self.process: asyncio.subprocess.Process | None = None
        self._worker: asyncio.Task[None] | None = None
        self._ready = asyncio.Event()
        self._changed = changed
        self._job = None
        self._state_dir = state_dir
        self._retry_delay = 2.0

    def _ensure_identity(self) -> None:
        path = self._state_dir / "tunnel_identity"
        if not path.exists():
            key = Ed25519PrivateKey.generate().private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH,
                serialization.NoEncryption(),
            )
            # Особисті ключі SSH не читаємо; цей ключ належить лише цьому майнеру.
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(key)
        if sys.platform == "win32":
            # mode=0600 не прибирає успадковані Windows ACE. OpenSSH відхиляє
            # ключ як «bad permissions», навіть коли він лежить у LocalAppData.
            import ntsecuritycon
            import win32api
            import win32con
            import win32security

            token = win32security.OpenProcessToken(
                win32api.GetCurrentProcess(), win32con.TOKEN_QUERY
            )
            try:
                user = win32security.GetTokenInformation(token, win32security.TokenUser)[0]
            finally:
                token.Close()
            acl = win32security.ACL()
            acl.AddAccessAllowedAce(win32security.ACL_REVISION, ntsecuritycon.FILE_ALL_ACCESS, user)
            win32security.SetNamedSecurityInfo(
                str(path), win32security.SE_FILE_OBJECT,
                win32security.DACL_SECURITY_INFORMATION
                | win32security.PROTECTED_DACL_SECURITY_INFORMATION,
                None, None, acl, None,
            )
        else:
            path.chmod(0o600)

    def command(self, port: int, *, stable: bool = True) -> list[str]:
        """`stable=False` — випадкова адреса без ключа й акаунта; ім'я користувача ПК не йде."""
        null = "NUL" if sys.platform == "win32" else "/dev/null"
        known = (self._state_dir / "tunnel_known_hosts").as_posix()
        login = ["-i", str(self._state_dir / "tunnel_identity")] if stable else [
            "-o", "PubkeyAuthentication=no"]
        return [
            ssh_path(),
            "-n",
            "-T",
            "-F",
            null,
            "-o",
            "BatchMode=yes",
            "-o",
            "StrictHostKeyChecking=accept-new",
            "-o",
            f'UserKnownHostsFile="{known}"',
            "-o",
            f"GlobalKnownHostsFile={null}",
            "-o",
            "IdentitiesOnly=yes",
            "-o",
            "IdentityAgent=none",
            "-o",
            "ExitOnForwardFailure=yes",
            "-o",
            "ConnectTimeout=10",
            "-o",
            "ServerAliveInterval=30",
            "-o",
            "ServerAliveCountMax=3",
            *login,
            "-R",
            f"80:127.0.0.1:{port}",
            f"{'stable' if stable else 'free'}@{HOST}",
            "output=json",
        ]

    async def start(self, port: int) -> str:
        await self.stop()
        self._ready.clear()
        try:
            self._state_dir.mkdir(parents=True, exist_ok=True)
            self._ensure_identity()
            stable, plain = self.command(port), self.command(port, stable=False)
        except Exception as exc:
            self.error = f"{type(exc).__name__}: {exc}"
            raise
        self._retry_delay = 2.0
        self._worker = asyncio.create_task(self._supervise(stable, plain))
        try:
            await asyncio.wait_for(self._ready.wait(), timeout=30)
        except asyncio.CancelledError:
            await self.stop()
            raise
        except asyncio.TimeoutError:
            self.error = "SSH-тунель не видав адресу за 30 секунд; підключення повторюється"
            raise
        if not self.url:
            # Власник збереже локальний сервер; worker відновить тунель після мережі.
            raise RuntimeError(self.error)
        return self.url

    async def _supervise(self, stable: list[str], plain: list[str]) -> None:
        command = stable
        while True:
            try:
                await self._session(command)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if command is stable and REFUSED in str(exc):
                    # Зміну адреси APK дізнається сам: її передає зашифрований DeviceRelay.
                    # До сталої повертаємось після перезапуску панелі, а не щопівхвилини.
                    log.info("HTTPS-тунель: сталу адресу не видано, беремо звичайну")
                    command = plain
                    continue
                self.url = ""
                self.error = f"{type(exc).__name__}: {exc}"
                self._changed()
                self._ready.set()
                log.warning("HTTPS-тунель: %s; повтор через %.0f с", self.error, self._retry_delay)
            await asyncio.sleep(self._retry_delay)
            self._retry_delay = min(self._retry_delay * 2, 30)

    def _attach_job(self, process_id: int) -> None:
        if sys.platform != "win32":
            return
        import win32api
        import win32con
        import win32job

        self._job = win32job.CreateJobObject(None, "")
        info = win32job.QueryInformationJobObject(
            self._job, win32job.JobObjectExtendedLimitInformation
        )
        info["BasicLimitInformation"]["LimitFlags"] = win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        win32job.SetInformationJobObject(
            self._job, win32job.JobObjectExtendedLimitInformation, info
        )
        handle = win32api.OpenProcess(
            win32con.PROCESS_SET_QUOTA | win32con.PROCESS_TERMINATE, False, process_id
        )
        try:
            win32job.AssignProcessToJobObject(self._job, handle)
        finally:
            handle.Close()

    async def _session(self, command: list[str]) -> None:
        detail = ""
        try:
            self.process = await asyncio.create_subprocess_exec(
                *command,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
            )
            self._attach_job(self.process.pid)
            assert self.process.stdout is not None
            announced = False
            deadline = monotonic() + 20
            while True:
                raw = (
                    await self.process.stdout.readline()
                    if announced
                    else await asyncio.wait_for(
                        self.process.stdout.readline(), timeout=max(0.01, deadline - monotonic())
                    )
                )
                if not raw:
                    break
                line = raw.decode("utf-8", errors="replace").strip()
                address = tunnel_announcement(line)
                if address:
                    self.url, self.error = address, ""
                    announced = True
                    self._retry_delay = 2.0
                    self._ready.set()
                    self._changed()
                elif line and not line.startswith("{"):
                    detail = line[:300]
            code = await self.process.wait()
            raise RuntimeError(f"SSH завершився (код {code})" + (f": {detail}" if detail else ""))
        finally:
            await self._end_process()

    async def _end_process(self) -> None:
        process, self.process = self.process, None
        try:
            if process is not None and process.returncode is None:
                try:
                    process.terminate()
                except ProcessLookupError:
                    return
                try:
                    await asyncio.wait_for(process.wait(), 5)
                except asyncio.TimeoutError:
                    process.kill()
                    await process.wait()
        finally:
            if self._job is not None:
                self._job.Close()
                self._job = None
            self.url = ""

    async def stop(self) -> None:
        worker, self._worker = self._worker, None
        try:
            if worker is not None:
                worker.cancel()
                try:
                    await worker
                except asyncio.CancelledError:
                    pass
        finally:
            await self._end_process()
            self.error = ""
