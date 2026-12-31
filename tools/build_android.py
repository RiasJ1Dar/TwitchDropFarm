"""Збірка й підпис APK лише стандартними Android Build Tools та JDK."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core.config import VERSION


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sdk", type=Path, required=True)
    parser.add_argument("--keystore", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=Path("dist/android"))
    args = parser.parse_args()
    root = Path(__file__).resolve().parent.parent
    if args.keystore.resolve().is_relative_to(root):
        raise RuntimeError("Ключ підпису APK має бути поза репозиторієм")
    if not os.environ.get("TDF_APK_STOREPASS"):
        raise RuntimeError("Немає TDF_APK_STOREPASS")
    jdk = Path(os.environ["JAVA_HOME"]) / "bin"
    suffix = ".exe" if sys.platform == "win32" else ""
    tools = args.sdk.resolve() / "build-tools/36.0.0"
    android_jar = args.sdk.resolve() / "platforms/android-36/android.jar"
    # aapt2 на Windows не відкриває кириличні шляхи навіть через junction.
    build = Path(os.environ.get("PUBLIC", tempfile.gettempdir())) / "TwitchDropFarm-AndroidBuild"
    build.mkdir(exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="android-", dir=build))
    shutil.copytree(root / "android", work / "android")
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)

    def run(*command: str | Path) -> None:
        subprocess.run([str(value) for value in command], cwd=root, check=True)

    aapt = tools / ("aapt2" + suffix)
    generated, classes, dex = (work / name for name in ("generated", "classes", "dex"))
    for folder in (generated, classes, dex):
        folder.mkdir()
    run(aapt, "compile", "--dir", work / "android/res", "-o", work / "resources.zip")
    # Хвилини від 1970 року: кожна збірка новіша за попередню. Номер із VERSION
    # був однаковий у двох збірок 1.4, і телефон лишав стару замість нової.
    version_code = int(time.time() // 60)
    run(
        aapt,
        "link",
        "-o",
        work / "base.apk",
        "--manifest",
        work / "android/AndroidManifest.xml",
        "-I",
        android_jar,
        work / "resources.zip",
        "--java",
        generated,
        "--version-name",
        VERSION,
        "--version-code",
        str(version_code),
    )
    java_sources = sorted((work / "android/src").rglob("*.java")) + sorted(
        generated.rglob("*.java")
    )
    run(
        jdk / ("javac" + suffix),
        "--release",
        "8",
        "-encoding",
        "UTF-8",
        "-classpath",
        android_jar,
        "-d",
        classes,
        *java_sources,
    )
    run(jdk / ("jar" + suffix), "--create", "--file", work / "classes.jar", "-C", classes, ".")
    run(
        jdk / ("java" + suffix),
        "-cp",
        tools / "lib/d8.jar",
        "com.android.tools.r8.D8",
        "--min-api",
        "23",
        "--lib",
        android_jar,
        "--output",
        dex,
        work / "classes.jar",
    )
    shutil.copyfile(work / "base.apk", work / "unaligned.apk")
    with zipfile.ZipFile(work / "unaligned.apk", "a") as archive:
        for item in sorted(dex.glob("*.dex")):
            archive.write(item, item.name, compress_type=zipfile.ZIP_STORED)
    run(
        tools / ("zipalign" + suffix), "-f", "-p", "4", work / "unaligned.apk", work / "aligned.apk"
    )
    target = output / f"TwitchDropFarm-Remote-{VERSION}.apk"
    signer = tools / "lib/apksigner.jar"
    run(
        jdk / ("java" + suffix),
        "-jar",
        signer,
        "sign",
        "--ks",
        args.keystore,
        "--ks-key-alias",
        "tdfremote",
        "--ks-pass",
        "env:TDF_APK_STOREPASS",
        "--key-pass",
        "env:TDF_APK_STOREPASS",
        "--out",
        target,
        work / "aligned.apk",
    )
    run(jdk / ("java" + suffix), "-jar", signer, "verify", "--verbose", "--print-certs", target)
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    (output / (target.name + ".sha256")).write_text(
        digest + "  " + target.name + "\n", encoding="ascii"
    )
    (output / "build-metadata.json").write_text(
        json.dumps(
            {
                "version": VERSION,
                "version_code": version_code,
                "package": "ua.twitchdropfarm.remote",
                "min_sdk": 23,
                "target_sdk": 36,
                "sha256": digest,
                "size": target.stat().st_size,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"APK: {target.name}; SHA256 {digest}")


if __name__ == "__main__":
    main()
