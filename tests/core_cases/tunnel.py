"""Структуровані оголошення SSH, межі URL і відновлення після розриву."""

from __future__ import annotations

import asyncio
import json
import tempfile
from pathlib import Path
from unittest.mock import patch

from core.tunnel import QuickTunnel, public_tunnel_url, tunnel_announcement
from tests.core_cases.support import check


def tunnel_checks() -> None:
    check(
        "SSH приймає лише структуроване оголошення адреси",
        tunnel_announcement(json.dumps({"event": "tunnel", "url": "https://safe.tunnl.gg"}))
        == "https://safe.tunnl.gg",
    )
    for bad in (
        "Welcome https://admin.localhost.run",
        "https://safe.tunnl.gg",
        json.dumps({"event": "request", "url": "https://safe.tunnl.gg"}),
        json.dumps({"event": "tunnel", "url": "https://admin.localhost.run"}),
        "[]",
    ):
        check("SSH ігнорує банер або сторонню подію", not tunnel_announcement(bad))
    for bad in (
        "http://safe.tunnl.gg",
        "https://safe.tunnl.gg.evil.test",
        "https://x@safe.tunnl.gg",
        "https://safe.tunnl.gg?code=abc",
        "https://safe.tunnl.gg#abc",
        "https://safe.tunnl.gg/path",
        "https://safe.tunnl.gg:22",
        "https://-bad.tunnl.gg",
        "https://bad-.tunnl.gg",
    ):
        check("SSH відхиляє небезпечну адресу", not public_tunnel_url(bad))

    async def scenario(state_dir):
        processes = []

        class Process:
            def __init__(self, number):
                self.stdout = asyncio.StreamReader()
                self.pid, self.returncode = number, None
                self.done = asyncio.Event()
                self.stdout.feed_data(
                    (
                        json.dumps(
                            {
                                "event": "tunnel",
                                "url": f"https://session-{number}.tunnl.gg",
                            }
                        )
                        + "\n"
                    ).encode()
                )

            def terminate(self):
                self.returncode = 0
                self.stdout.feed_eof()
                self.done.set()

            def kill(self):
                self.terminate()

            async def wait(self):
                await self.done.wait()
                return self.returncode

        async def spawn(*_args, **_kwargs):
            process = Process(len(processes) + 1)
            processes.append(process)
            return process

        renewed = asyncio.Event()

        def changed():
            if tunnel.url == "https://session-2.tunnl.gg":
                renewed.set()

        tunnel = QuickTunnel(changed, state_dir=state_dir)
        with (
            patch("core.tunnel.ssh_path", return_value="ssh"),
            patch.object(tunnel, "_attach_job"),
            patch("core.tunnel.asyncio.create_subprocess_exec", spawn),
        ):
            try:
                await tunnel.start(8765)
                check("SSH перший запуск видає адресу", tunnel.url == "https://session-1.tunnl.gg")
                command = tunnel.command(8765)
                check(
                    "SSH не використовує ключі чи агент користувача",
                    "IdentitiesOnly=yes" in command and "IdentityAgent=none" in command
                    and str(state_dir / "tunnel_identity") in command,
                )
                check("SSH використовує сталу адресу", "stable@proxy.tunnl.gg" in command)
                identity = (state_dir / "tunnel_identity").read_bytes()
                tunnel._ensure_identity()
                check("SSH зберігає той самий ключ", identity
                      == (state_dir / "tunnel_identity").read_bytes())
                check("SSH відхиляє зміну host key", "StrictHostKeyChecking=accept-new" in command)
                tunnel._retry_delay = 0.001
                processes[0].terminate()

                await asyncio.wait_for(renewed.wait(), 1)
                check("SSH автоматично відновлюється після розриву", len(processes) == 2)
                check("SSH відновлення очищає помилку", tunnel.error == "")
            finally:
                await tunnel.stop()
            check(
                "SSH stop завершує процес і worker",
                processes[-1].returncode is not None and tunnel._worker is None,
            )
            check("SSH stop відкликає адресу", tunnel.url == "")
            count = len(processes)
            await asyncio.sleep(0.01)
            check("SSH після stop не підключається знову", len(processes) == count)

    with tempfile.TemporaryDirectory(prefix="tdf tunnel ") as folder:
        asyncio.run(scenario(Path(folder)))
