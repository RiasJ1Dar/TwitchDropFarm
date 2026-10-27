"""Мінімальний SDK у вказаній теці; офіційні пакети Google з перевіркою checksum."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import zipfile
from pathlib import Path
from urllib.request import urlopen
from xml.etree import ElementTree

PACKAGES = {
    "platforms;android-36": ("platforms/android-36", "android.jar"),
    "build-tools;36.0.0": ("build-tools/36.0.0", "aapt2.exe"),
    "platform-tools": ("platform-tools", "adb.exe"),
}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sdk", type=Path, required=True)
    args = parser.parse_args()
    sdk = args.sdk.resolve()
    sdk.mkdir(parents=True, exist_ok=True)
    source = "https://dl.google.com/android/repository/repository2-1.xml"
    with urlopen(source, timeout=60) as response:
        data = response.read()
        if b"<!DOCTYPE" in data or b"<!ENTITY" in data:
            raise RuntimeError("Unexpected XML entity in Google SDK metadata")
        metadata = ElementTree.fromstring(data)  # noqa: S314 — DTD та entities заборонені вище
    result = []
    for name, (subdir, marker) in PACKAGES.items():
        destination = sdk / subdir
        if (destination / marker).exists():
            print(name + ": already present")
            continue
        package = next(
            p
            for p in metadata.iter()
            if p.tag.endswith("remotePackage") and p.attrib.get("path") == name
        )
        archives = package.find("archives")
        assert archives is not None
        archive = next(a for a in archives if a.findtext("host-os") in ("windows", None))
        complete = archive.find("complete")
        assert complete is not None
        filename = complete.findtext("url")
        expected = complete.findtext("checksum")
        if not filename or not expected or "/" in filename or "\\" in filename:
            raise RuntimeError("Invalid Google SDK metadata")
        source = f"https://dl.google.com/android/repository/{filename}"
        with urlopen(source, timeout=180) as response:  # noqa: S310 — HTTPS Google + basename вище
            data = response.read()
        if hashlib.sha1(data).hexdigest() != expected:  # noqa: S324 — checksum формату Google SDK
            raise RuntimeError("Google SDK checksum mismatch")
        destination.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(io.BytesIO(data)) as bundle:
            paths = [Path(entry.filename).parts for entry in bundle.infolist()]
            prefixes = {parts[0] for parts in paths if parts}
            if len(prefixes) != 1:
                raise RuntimeError("Unexpected SDK archive layout")
            for entry in bundle.infolist():
                relative = Path(*Path(entry.filename).parts[1:])
                target = (destination / relative).resolve()
                if not target.is_relative_to(destination.resolve()):
                    raise RuntimeError("SDK archive path escapes destination")
                if entry.is_dir() or not relative.parts:
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(bundle.read(entry))
        if not (destination / marker).is_file():
            raise RuntimeError("SDK package marker missing")
        result.append(
            {"package": name, "file": filename, "sha256": hashlib.sha256(data).hexdigest()}
        )
        print(name + ": checksum verified")
    (sdk / "bootstrap-evidence.json").write_text(json.dumps(result, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
