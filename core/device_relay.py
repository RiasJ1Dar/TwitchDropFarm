"""Пошук нової адреси: ntfy бачить лише AES-GCM шифротекст, без ключа керування."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import os
from collections.abc import Callable
from time import monotonic, time

import aiohttp
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from core.device_pairing import DevicePairing
from core.tunnel import public_tunnel_url

log = logging.getLogger("TwitchDrops")
RELAY_URL = "https://ntfy.sh/"
AAD = b"TwitchDropFarm/remote/v1"
RECORD_LIFETIME = 8 * 60 * 60
RENEW_INTERVAL = 4 * 60 * 60


def relay_topic(key: str) -> str:
    return hashlib.sha256(key.encode("ascii")).hexdigest()


def encrypt_address(key: str, url: str) -> str:
    if not public_tunnel_url(url):
        raise ValueError("Invalid remote address")
    now = int(time())
    payload = json.dumps({"url": url, "issued": now, "expires": now + RECORD_LIFETIME}).encode()
    nonce = os.urandom(12)
    secret = base64.urlsafe_b64decode(key + "=")
    ciphertext = AESGCM(secret).encrypt(nonce, payload, AAD)
    return "TDFR1." + base64.urlsafe_b64encode(nonce + ciphertext).decode().rstrip("=")


class DeviceRelay:
    def __init__(self, devices: DevicePairing, address: Callable[[], str]) -> None:
        self.devices, self.address = devices, address
        self.error = ""
        self._published: dict[str, tuple[str, float]] = {}
        self._retry: dict[str, float] = {}

    async def publish(self, session: aiohttp.ClientSession) -> None:
        url = self.address()
        if not public_tunnel_url(url):
            return
        keys = self.devices.relay_keys()
        self._published = {key: item for key, item in self._published.items() if key in keys}
        self._retry = {key: at for key, at in self._retry.items() if key in keys}
        for identity, key in keys.items():
            previous, at = self._published.get(identity, ("", 0.0))
            if ((url == previous and monotonic() - at < RENEW_INTERVAL)
                    or self._retry.get(identity, 0) > monotonic()):
                continue
            try:
                async with session.post(
                    RELAY_URL + relay_topic(key), data=encrypt_address(key, url),
                    headers={"Content-Type": "text/plain", "X-Firebase": "no"},
                    allow_redirects=False,
                ) as response:
                    if response.status != 200:
                        delay = 900 if response.status == 429 else 60
                        self._retry[identity] = monotonic() + delay
                        raise RuntimeError(f"HTTP {response.status}")
                    await response.read()
                self._published[identity] = (url, monotonic())
                self._retry.pop(identity, None)
                self.error = ""
            except (aiohttp.ClientError, asyncio.TimeoutError, RuntimeError) as exc:
                self._retry.setdefault(identity, monotonic() + 60)
                # Виняток aiohttp може містити адресу приватної теми — не друкувати його URL.
                self.error = type(exc).__name__
                log.warning("APK: адреса не опублікована в каналі пошуку (%s)", self.error)

    async def run(self) -> None:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12)) as session:
            while True:
                try:
                    await self.publish(session)
                except Exception as exc:
                    self.error = type(exc).__name__
                    log.warning("APK: помилка каналу пошуку (%s)", self.error)
                await asyncio.sleep(5)
