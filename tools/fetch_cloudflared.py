"""Підготовка перевіреного standalone-помічника перед PyInstaller."""

from __future__ import annotations

import hashlib
import io
import platform
import sys
import tarfile
from pathlib import Path
from urllib.request import urlopen

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core.tunnel_assets import ASSETS, VERSION


def main() -> None:
    target = (platform.system(), platform.machine())
    if target not in ASSETS:
        raise RuntimeError(f"cloudflared: непідтримана платформа {target}")
    asset, expected = ASSETS[target]
    with urlopen(
        f"https://github.com/cloudflare/cloudflared/releases/download/{VERSION}/{asset}",
        timeout=120,
    ) as response:
        data = response.read()
    if hashlib.sha256(data).hexdigest() != expected:
        raise RuntimeError("cloudflared: SHA256 не збігся; файл не буде виконаний")
    if asset.endswith(".tgz"):
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
            candidates = [
                m for m in archive.getmembers() if m.isfile() and Path(m.name).name == "cloudflared"
            ]
            if len(candidates) != 1:
                raise RuntimeError("cloudflared: неоднозначний вміст архіву")
            source = archive.extractfile(candidates[0])
            if source is None:
                raise RuntimeError("cloudflared: немає бінарника в архіві")
            data = source.read()
    folder = Path(__file__).resolve().parent.parent / "vendor"
    folder.mkdir(exist_ok=True)
    binary = folder / ("cloudflared.exe" if target[0] == "Windows" else "cloudflared")
    binary.write_bytes(data)
    binary.chmod(0o755)
    with urlopen(
        f"https://raw.githubusercontent.com/cloudflare/cloudflared/{VERSION}/LICENSE", timeout=30
    ) as response:
        (folder / "cloudflared-LICENSE").write_bytes(response.read())
    print(f"cloudflared {VERSION}: SHA256 verified; {binary.name}")


if __name__ == "__main__":
    main()
