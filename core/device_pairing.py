"""Одноразове запрошення й окремі відкличні ключі телефонів, без Telegram."""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic
from typing import TypedDict

from core.tunnel import public_tunnel_url

INVITE_SECONDS = 300
MAX_DEVICES = 10


class Device(TypedDict):
    id: str
    name: str
    digest: str
    created_at: str
    relay_key: str


class DevicePairing:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._devices: list[Device] | None = None
        self._invite = ""
        self._expires = 0.0
        self._origin = ""

    def _load(self) -> list[Device]:
        if self._devices is None:
            if not self.path.exists():
                self._devices = []
            else:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                if (not isinstance(data, dict) or data.get("version") != 1
                        or not isinstance(data.get("devices"), list)
                        or len(data["devices"]) > MAX_DEVICES):
                    raise ValueError("Invalid remote device storage")
                devices: list[Device] = []
                for row in data["devices"]:
                    if (not isinstance(row, dict)
                            or set(row) != {"id", "name", "digest", "created_at", "relay_key"}
                            or any(not isinstance(value, str) for value in row.values())
                            or not re.fullmatch(r"[A-Za-z0-9_-]{16}", row["id"])
                            or not re.fullmatch(r"[0-9a-f]{64}", row["digest"])
                            or not re.fullmatch(r"[A-Za-z0-9_-]{43}", row["relay_key"])
                            or not 1 <= len(row["name"]) <= 64
                            or any(item["id"] == row["id"] for item in devices)):
                        raise ValueError("Invalid remote device storage")
                    devices.append(Device(id=row["id"], name=row["name"],
                                          digest=row["digest"], created_at=row["created_at"],
                                          relay_key=row["relay_key"]))
                self._devices = devices
        return self._devices

    def _save(self, devices: list[Device]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        with temporary.open("w", encoding="utf-8") as stream:
            json.dump({"version": 1, "devices": devices}, stream, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(self.path)
        self._devices = devices

    def list_devices(self) -> list[dict[str, str]]:
        return [{"id": row["id"], "name": row["name"], "created_at": row["created_at"]}
                for row in self._load()]

    def invite(self, origin: str) -> str:
        if not public_tunnel_url(origin):
            raise ValueError("Public HTTPS panel required")
        if len(self._load()) >= MAX_DEVICES:
            raise ValueError("Remote device limit reached")
        self._invite = secrets.token_urlsafe(32)
        self._expires = monotonic() + INVITE_SECONDS
        self._origin = origin
        return f"TDF1|{origin}|{self._invite}"

    def cancel_invite(self, invitation: str | None = None) -> None:
        current = f"TDF1|{self._origin}|{self._invite}"
        if invitation is not None and not secrets.compare_digest(
            invitation.encode(), current.encode()
        ):
            return
        self._invite, self._origin, self._expires = "", "", 0.0

    def invitation_seconds(self, invitation: str) -> int:
        current = f"TDF1|{self._origin}|{self._invite}"
        return self.invite_seconds_left if secrets.compare_digest(
            invitation.encode(), current.encode()) else 0

    @property
    def invite_seconds_left(self) -> int:
        return max(0, int(self._expires - monotonic() + 0.999)) if self._invite else 0

    def redeem(self, code: str, name: str, origin: str) -> tuple[str, str]:
        if (not self._invite or monotonic() >= self._expires or origin != self._origin
                or not re.fullmatch(r"[A-Za-z0-9_-]{43}", code)
                or not secrets.compare_digest(code, self._invite)):
            raise PermissionError("Pairing invitation invalid or expired")
        name = name.strip()
        if not 1 <= len(name) <= 64 or any(not char.isprintable() for char in name):
            raise ValueError("Invalid device name")
        devices = self._load()
        if len(devices) >= MAX_DEVICES:
            raise ValueError("Remote device limit reached")
        identity, token = secrets.token_urlsafe(12), secrets.token_urlsafe(32)
        row: Device = {
            "id": identity, "name": name, "digest": hashlib.sha256(token.encode()).hexdigest(),
            "created_at": datetime.now(timezone.utc).isoformat(),
            "relay_key": secrets.token_urlsafe(32),
        }
        self._save([*devices, row])
        self.cancel_invite()
        return identity, token

    def authenticate(self, credential: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9_-]{16}\.[A-Za-z0-9_-]{43}", credential):
            return ""
        identity, token = credential.split(".")
        digest = hashlib.sha256(token.encode()).hexdigest()
        return next((row["id"] for row in self._load() if row["id"] == identity
                     and secrets.compare_digest(row["digest"], digest)), "")

    def revoke(self, identity: str) -> None:
        self._save([row for row in self._load() if row["id"] != identity])

    def relay_keys(self) -> dict[str, str]:
        return {row["id"]: row["relay_key"] for row in self._load()}
