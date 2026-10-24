"""Модульне оновлення: лише файли з іншим SHA-256, потім перевірка хешем.

Як у СЗІ, але без крипти — репозиторій публічний. Манифест перелічує
відносні шляхи й sha256. Блоб на дзеркалі зветься хешем: незмінений файл
має те саме ім'я і не качається. Підміна — після виходу процесу, бо
працюючий `.exe` на Windows не перезапишеш.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import subprocess
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

import aiohttp

from core.config import APP_DIR, FROZEN, STATE_DIR, UPDATE_MANIFEST_URL, VERSION

log = logging.getLogger("TwitchDrops")

STAGE_DIR = STATE_DIR / "update-stage"
APPLY_BAT = STATE_DIR / "apply-update.cmd"
# Журнал самої підміни: скрипт працює після виходу програми, і без цього файлу
# збій у ньому не лишав жодного слова ніде.
APPLY_LOG = STATE_DIR / "update-apply.log"
# Програма створює цей файл, коли справді піднялась. Скрипт підміни чекає на
# нього, щоб відрізнити «оновлення встало» від «нова збірка не запускається».
STARTED_FLAG = STATE_DIR / "started.flag"
CHUNK = 256 * 1024
# 24.10 GitHub віддав CSP понад стандартні 8190 байтів aiohttp: перевірка
# падала ще до манифесту. Межа стосується лише HTTP-запитів оновлення.
MAX_UPDATE_HEADER_FIELD = 64 * 1024
# 2.0.0 вийшла раніше за 1.0.x — порівнюємо лише всередині тієї ж мажорної лінії
USER_AGENT = f"TwitchDropFarm/{VERSION}"
# Відкрита половина Ed25519. Приватна — лише GitHub Secret MANIFEST_SIGNING_KEY.
MANIFEST_PUBLIC_KEY = bytes.fromhex(
    "a5e41e86e2808ba7176d274ed62b216671be98c52cfebe1fa9b6bdbf30e29260"
)


@dataclass(frozen=True)
class FileSpec:
    path: str
    sha256: str
    size: int
    url: str | None = None

    @property
    def digest(self) -> str:
        return self.sha256.lower()


@dataclass(frozen=True)
class Manifest:
    version: str
    files: tuple[FileSpec, ...]
    base_url: str = ""


@dataclass(frozen=True)
class FetchItem:
    spec: FileSpec
    dest: Path
    url: str


def parse_version(text: str) -> tuple[int, ...]:
    body = text.strip().lstrip("vV")
    parts: list[int] = []
    for chunk in body.split("."):
        digits = "".join(ch for ch in chunk if ch.isdigit())
        if digits == "" and parts:
            break
        if digits:
            parts.append(int(digits))
    return tuple(parts) or (0,)


def same_line(left: str, right: str) -> bool:
    a, b = parse_version(left), parse_version(right)
    return a[0] == b[0]


def is_newer(candidate: str, current: str) -> bool:
    """Чи кандидат новіший. Інша мажорна лінія (2.x при 1.x) — ні."""
    if not same_line(candidate, current):
        return False
    return parse_version(candidate) > parse_version(current)


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            block = handle.read(CHUNK)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def safe_rel(raw: str) -> Path:
    rel = Path(raw.replace("\\", "/"))
    if rel.is_absolute() or ".." in rel.parts or rel.parts[:1] == ("",):
        raise ValueError(f"небезпечний шлях у манифесті: {raw}")
    return rel


def read_manifest(payload: Any, *, source: str = "") -> Manifest:
    if not isinstance(payload, dict):
        raise ValueError("манифест має бути об'єктом")
    version = str(payload.get("version") or "").strip()
    if not version:
        raise ValueError("у манифесті немає version")
    raw_files = payload.get("files")
    if not isinstance(raw_files, list) or not raw_files:
        raise ValueError("у манифесті немає files")
    files: list[FileSpec] = []
    for item in raw_files:
        if not isinstance(item, dict):
            raise ValueError("елемент files має бути об'єктом")
        path = str(item.get("path") or "").strip()
        digest = str(item.get("sha256") or "").strip().lower()
        if not path or len(digest) != 64 or any(ch not in "0123456789abcdef" for ch in digest):
            raise ValueError(f"поганий запис файлу: {item!r}")
        safe_rel(path)
        size = int(item.get("size") or 0)
        url = item.get("url")
        files.append(FileSpec(
            path=path, sha256=digest, size=size,
            url=str(url) if url else None,
        ))
    given = str(payload.get("base_url") or "").strip()
    if given:
        base = given if given.endswith("/") else given + "/"
    elif source.endswith("manifest.json"):
        base = source.rsplit("/", 1)[0] + "/"
    else:
        base = source if source.endswith("/") else (source + "/" if source else "")
    return Manifest(version=version, files=tuple(files), base_url=base)


def blob_url(spec: FileSpec, manifest: Manifest) -> str:
    if spec.url:
        return spec.url
    if not manifest.base_url:
        raise ValueError(f"немає URL для {spec.path}")
    return urljoin(manifest.base_url, spec.digest)


def plan_fetch(manifest: Manifest, root: Path) -> list[FetchItem]:
    """Що качати: лише файли, чий локальний SHA-256 інший або яких немає."""
    wanted: list[FetchItem] = []
    for spec in manifest.files:
        local = root / safe_rel(spec.path)
        if local.is_file() and file_sha256(local) == spec.digest:
            continue
        wanted.append(FetchItem(
            spec=spec,
            dest=STAGE_DIR / safe_rel(spec.path),
            url=blob_url(spec, manifest),
        ))
    return wanted


def verify_staged(items: Iterable[FetchItem]) -> None:
    for item in items:
        if not item.dest.is_file():
            raise ValueError(f"немає звантаженого {item.spec.path}")
        got = file_sha256(item.dest)
        if got != item.spec.digest:
            raise ValueError(
                f"хеш не зійшовся для {item.spec.path}: {got} ≠ {item.spec.digest}"
            )
        if item.spec.size and item.dest.stat().st_size != item.spec.size:
            raise ValueError(f"розмір не зійшовся для {item.spec.path}")


def _oem_encoding() -> str:
    """Кодування, яким `cmd.exe` читає `.cmd`. Не UTF-8 і не ANSI."""
    try:
        import ctypes

        return f"cp{ctypes.windll.kernel32.GetOEMCP()}"
    except Exception:
        return "cp866"


def write_apply_script() -> Path:
    """Скрипт підміни. Жодного шляху в тілі — усе приходить аргументами.

    Кирилиця в тілі `.cmd` не виживає: файл пишеться в одному кодуванні, а
    `cmd.exe` читає його в консольному, і `C:\\Users\\Користувач\\…` стає мусором —
    `xcopy` каже «File not found», оновлення не встає. Спіймано 17.08 живою
    перевіркою: саме на цій машині воно й не встало б, бо ім'я користувача
    кириличне.

    Короткі 8.3 імена (`ГАРТУН~1`) цього не рятують: `GetShortPathName` віддає
    коротке ім'я лише для наявного шляху, а 8.3 на томі можуть бути й вимкнені.
    Тому шляхи передаються **аргументами процесу**: їх несе `CreateProcessW` у
    Unicode, вони не проходять через кодування файлу взагалі, а тіло скрипта
    лишається чистим ASCII назавжди.

    Свій журнал скрипт веде тому, що працює вже після виходу програми: при
    збої в самій підміні жодного слова не лишалось би ні у вікні, ні в
    `log.txt` — оновлення просто «не сталося», і зрозуміти чому було нічим.

    cmd, не PowerShell: ESET ріже мережу в powershell.exe. Мережа тут не
    потрібна, але тримати той самий канал безпечніше.
    """
    APPLY_BAT.parent.mkdir(parents=True, exist_ok=True)
    body = (
        "@echo off\r\n"
        "setlocal\r\n"
        "set STAGE=%~1\r\n"
        "set DEST=%~2\r\n"
        "set PID=%~3\r\n"
        "set EXE=%~4\r\n"
        "set LOG=%~5\r\n"
        # Тільки ASCII і тільки дозапис: шапку зі шляхами вже написав Python у
        # UTF-8, а `echo` кирилицю псує — cp866 не має ні «і», ні «ї», ні «є».
        # Так файл лишається читабельним цілком.
        "set NAME=%~6\r\n"
        "set ARGS=%~7\r\n"
        "set FLAG=%~8\r\n"
        "echo waiting for pid %PID% and image %NAME% >> \"%LOG%\"\r\n"
        ":wait\r\n"
        # `ping`, а не `timeout`: скрипт запускається відв'язаним, без консолі,
        # а `timeout` без неї падає з «Input redirection is not supported» —
        # цикл очікування зависав назавжди. Спіймано живою перевіркою 17.08.
        "ping -n 2 127.0.0.1 >nul\r\n"
        "tasklist /FI \"PID eq %PID%\" | find \"%PID%\" >nul && goto wait\r\n"
        # Чекати на один PID замало. PyInstaller onefile тримає ДВА процеси:
        # батьківський розпаковує себе у %TEMP% і запускає дочірній, а той і
        # тримає файл. 18.08 підміна через це впала зі «Sharing violation», і
        # оновлення мовчки не встало. Тому чекаємо, поки зникне саме ім'я.
        # Обмежене очікування, не вічне. 18.08 скрипт завис назавжди: програма
        # перед виходом перезапускала себе сама, ім'я процесу з'являлось знову,
        # і цикл не мав виходу. Саму причину усунено (перезапуск робить лише
        # цей скрипт), але запобіжник лишається: краще спробувати копіювати й
        # чесно впасти, ніж мовчки висіти в пам'яті.
        "set WAIT=0\r\n"
        ":wait_image\r\n"
        "set /a WAIT+=1\r\n"
        "if %WAIT% GTR 30 (\r\n"
        "  echo image still running after %WAIT% checks, trying anyway >> \"%LOG%\"\r\n"
        "  goto copy_start\r\n"
        ")\r\n"
        "ping -n 2 127.0.0.1 >nul\r\n"
        "tasklist /FI \"IMAGENAME eq %NAME%\" | find /I \"%NAME%\" >nul "
        "&& goto wait_image\r\n"
        ":copy_start\r\n"
        "echo all processes gone, copying >> \"%LOG%\"\r\n"
        # Копія робочої збірки поруч. Автоматично нею ніхто не
        # користується — це ручний шлях назад, коли нова версія
        # виявилась гіршою. Прибирається при наступному старті.
        "copy /Y \"%EXE%\" \"%EXE%.old\" >> \"%LOG%\" 2>&1\r\n"
        # Кілька спроб: Windows звільняє файл не миттєво після виходу процесу —
        # антивірус чи індексатор можуть потримати його ще секунду-дві.
        "set TRY=0\r\n"
        ":copy\r\n"
        "set /a TRY+=1\r\n"
        "xcopy /E /Y /I \"%STAGE%\\*\" \"%DEST%\\\" >> \"%LOG%\" 2>&1\r\n"
        "if not errorlevel 1 goto copied\r\n"
        "echo copy attempt %TRY% failed >> \"%LOG%\"\r\n"
        "if %TRY% GEQ 5 (\r\n"
        "  echo XCOPY FAILED after %TRY% tries - files not replaced >> \"%LOG%\"\r\n"
        "  echo starting old build back >> \"%LOG%\"\r\n"
        "  start \"\" \"%EXE%\" %ARGS%\r\n"
        "  exit /b 1\r\n"
        ")\r\n"
        "ping -n 3 127.0.0.1 >nul\r\n"
        "goto copy\r\n"
        ":copied\r\n"
        "echo copied, removing stage >> \"%LOG%\"\r\n"
        # ⚠️ Пауза перед запуском, а не одразу. 01.09 нова збірка на
        # чужому ПК показала «Failed to load Python DLL … _MEI…\python314.dll»
        # і піднялась лише з другої спроби. Бутлоадер onefile
        # розпаковує себе з .exe у %TEMP%, а щойно записаний файл на
        # 24 МБ ще тримає антивірус: читання дає не весь архів, і
        # рантайму в теці не виявляється. Кілька секунд коштують
        # нічого, а помилка на старті коштує довіри до оновлення.
        "ping -n 6 127.0.0.1 >nul\r\n"
        "rmdir /S /Q \"%STAGE%\"\r\n"
        "echo starting app >> \"%LOG%\"\r\n"
        # З тими самими аргументами: інакше після оновлення програма підіймалась
        # без `--log`, і журнал мовчки переставав вестися.
        # ⚠️ Запуск — ще не успіх, і перевіряти живий процес тут МАЛО:
        # коли бутлоадер не знаходить python DLL, він показує вікно
        # помилки, і процес при цьому цілком живий. Тому чекаємо на
        # маркер, який пише сама програма, піднявшись.
        #
        # 01–06.09 нова збірка на чужому ПК тричі показала «Failed to
        # load Python DLL … python314.dll» — і щоразу піднімалась із
        # ДРУГОЇ спроби, коли людина тиснула OK і запускала ще раз.
        # Причина не знайдена: пауза перед запуском її не прибрала.
        # Але робити цю роботу руками людина не мусить — повторний
        # запуск тут рівно те саме, що вона й робила.
        "del /F /Q \"%FLAG%\" >nul 2>&1\r\n"
        "set TRY=0\r\n"
        ":launch\r\n"
        "set /a TRY+=1\r\n"
        "echo start attempt %TRY% >> \"%LOG%\"\r\n"
        # ⚠️ ОСЬ ЗВІДКИ БРАЛАСЬ «Failed to load Python DLL». Журнал
        # підміни з чужого ПК (06.09) показав скрипт, що відпрацював
        # ДВІЧІ: два «copying», два «starting app», два «done». Дві
        # копії бутлоадера стартували одночасно й розпаковували рантайм
        # в ОДНУ Й ТУ САМУ теку `%TEMP%\_MEIxxxxx` — ім'я теки в усіх
        # трьох скаргах було те саме. Друга не знаходила python DLL,
        # бо перша ще її туди клала.
        #
        # Тому перед запуском питаємо, чи програма вже не піднялась.
        # У гілці повтору це не заважає: там процес щойно знято
        # `taskkill`, тож перевірка його не побачить.
        "tasklist /FI \"IMAGENAME eq %NAME%\" | find /I \"%NAME%\" >nul && (\r\n"
        "  echo already running, not starting a second copy >> \"%LOG%\"\r\n"
        "  goto finish\r\n"
        ")\r\n"
        "start \"\" \"%EXE%\" %ARGS%\r\n"
        "set W=0\r\n"
        ":waitflag\r\n"
        "if exist \"%FLAG%\" goto confirmed\r\n"
        "set /a W+=1\r\n"
        "if %W% GEQ 25 goto retry\r\n"
        "ping -n 2 127.0.0.1 >nul\r\n"
        "goto waitflag\r\n"
        ":retry\r\n"
        "echo attempt %TRY% did not confirm start >> \"%LOG%\"\r\n"
        # Друга спроба — остання. Далі не вбиваємо: якщо маркера немає
        # не через збій старту, а тому що програмі нікуди його писати,
        # нескінченні перезапуски були б гіршими за саму помилку.
        "if %TRY% GEQ 2 (\r\n"
        "  echo GAVE UP WAITING FOR START >> \"%LOG%\"\r\n"
        "  goto finish\r\n"
        ")\r\n"
        # Знімаємо те, що зависло: вікно помилки бутлоадера тримає
        # процес живим, і без цього друга спроба стала б другою копією.
        "taskkill /F /IM \"%NAME%\" >> \"%LOG%\" 2>&1\r\n"
        "ping -n 3 127.0.0.1 >nul\r\n"
        "goto launch\r\n"
        ":confirmed\r\n"
        "echo app confirmed start on attempt %TRY% >> \"%LOG%\"\r\n"
        ":finish\r\n"
        "echo done >> \"%LOG%\"\r\n"
    )
    APPLY_BAT.write_text(body, encoding="ascii")
    return APPLY_BAT


def launch_apply(script: Path, *, exe: Path, dest: Path, pid: int,
                 args: str = "") -> None:
    """Пускає скрипт так, щоб він пережив вихід програми й не блимнув вікном.

    `CREATE_NO_WINDOW`, а не `DETACHED_PROCESS`: відв'язаний процес лишається
    зовсім без консолі, і тоді в скрипті не працює ні `timeout`, ні конвеєр
    `tasklist | find` — цикл очікування зависав назавжди, файли не
    підмінювались, а в журналі лишався єдиний рядок «waiting for pid».
    Спіймано живою перевіркою 17.08, двома заходами.
    """
    from time import strftime

    APPLY_LOG.write_text(
        f"=== {strftime('%Y-%m-%d %H:%M:%S')} застосування оновлення\n"
        f"стейдж: {STAGE_DIR}\n"
        f"тека:   {dest}\n"
        f"запуск: {exe} {args}\n",
        encoding="utf-8",
    )
    detached = 0x08000000 | 0x00000200  # CREATE_NO_WINDOW | NEW_PROCESS_GROUP
    subprocess.Popen(
        [
            os.environ.get("COMSPEC", "cmd.exe"), "/c", str(script),
            str(STAGE_DIR), str(dest), str(pid), str(exe), str(APPLY_LOG),
            exe.name, args, str(STARTED_FLAG),
        ],
        creationflags=detached,
        close_fds=True,
    )


def apply_outcome() -> tuple[str, str]:
    """Чим скінчилась минула підміна: ("ok"|"failed"|"none", подробиці).

    Скрипт працює вже після виходу програми, тож про його провал ніхто не
    дізнавався: 18.08 підміна впала зі «Sharing violation», оновлення мовчки не
    встало, і людина побачила лише те, що версія не змінилась. Тепер новий
    запуск читає журнал і каже вголос.
    """
    try:
        body = APPLY_LOG.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return "none", ""
    if "XCOPY FAILED" in body:
        return "failed", _why_copy_failed(body)
    if "done" in body:
        return "ok", ""
    return "none", ""


# Рядки, які пише сам скрипт підміни. Усе інше в журналі — голос `xcopy`,
# і саме він знає, чому копіювання не вдалось.
OUR_LINES = (
    "===", "стейдж:", "тека:", "запуск:", "waiting for", "image still",
    "all processes gone", "copy attempt", "XCOPY FAILED", "starting",
    "copied", "removing stage", "done", "NEW BUILD", "ROLLED BACK",
    "NO BACKUP",
)

# Що `xcopy` каже і що це означає людською.
COPY_REASONS = (
    ("Sharing violation", "файл був зайнятий іншим процесом"),
    ("Access is denied", "немає прав на теку програми"),
    ("Insufficient disk space", "на диску не лишилось місця"),
    ("File not found", "файли оновлення зникли до копіювання"),
    ("Invalid drive", "теку програми не знайдено"),
    ("cannot be copied onto itself", "копіювання саме в себе"),
)


def _why_copy_failed(body: str) -> str:
    """Причина провалу підміни — словами, а не «не вдалося замінити файли».

    ⚠️ Так виглядав глухий кут 05.09: у програмі стояло «Оновлення не встало:
    не вдалося замінити файли», і далі йти було нікуди. А `xcopy` у цей самий
    журнал писав, що саме сталось — просто ніхто того рядка не читав. Тепер
    відомі причини перекладаємо, а незнайомий рядок віддаємо як є: краще
    показати сире повідомлення, ніж проковтнути його заради охайного тексту.
    """
    for marker, human in COPY_REASONS:
        if marker in body:
            return human
    unknown = [
        line.strip() for line in body.splitlines()
        if line.strip() and not line.strip().startswith(OUR_LINES)
    ]
    if unknown:
        return f"не вдалося замінити файли: {unknown[-1][:160]}"
    return "не вдалося замінити файли"


def confirm_started() -> None:
    """Каже скриптові підміни, що програма справді піднялась.

    Без цього маркера скрипт не відрізнить «оновлення встало» від «нова збірка
    показує вікно помилки»: у другому випадку процес теж живий, бо діалог
    бутлоадера тримає його.
    """
    try:
        STARTED_FLAG.parent.mkdir(parents=True, exist_ok=True)
        STARTED_FLAG.write_text(VERSION, encoding="utf-8")
    except OSError as error:
        # не привід валити запуск: скрипт зробить другу спробу й здасться
        log.debug(f"Не вдалось позначити старт: {error}")


def drop_backup() -> None:
    """Прибирає копію попередньої збірки — програма піднялась, вона не потрібна.

    Копію лишає скрипт підміни поруч із `.exe`. Тримати її вічно означало б
    носити зайві 24 МБ і плутати людину двома файлами в теці; тримати рівно
    до першого успішного старту — рівно те, для чого вона робилась.
    """
    backup = APP_DIR / "TwitchDropFarm.exe.old"
    try:
        backup.unlink(missing_ok=True)
    except OSError as error:
        # не привід псувати запуск: файл просто полежить до наступного разу
        log.debug(f"Не вдалось прибрати {backup.name}: {error}")


def sweep_stale_bundles() -> int:
    r"""Прибирає розпаковані теки `_MEI*`, які лишились від аварійних виходів.

    ⚠️ Це не дрібниця. Onefile-збірка на кожному запуску розпаковує рантайм у
    `%TEMP%\_MEIxxxxx` — у нас це 43 МБ — і прибирає його сама, коли процес
    завершується нормально. Коли не завершується (падіння бутлоадера, вбитий
    процес, вимкнене живлення), тека лишається назавжди, і прибирати її нікому.
    01.09 на одній машині за вечір набралось три штуки, 127 МБ.

    Дві обережності, без яких прибирання було б гіршим за сміття:

    * чужих не чіпаємо — тека вважається нашою, лише якщо в ній лежать наші
      переклади. У `%TEMP%` можуть жити теки будь-якої іншої onefile-програми;
    * теку живого процесу теж не чіпаємо, і перевіряємо це перейменуванням.
      Windows не дасть перейменувати теку із завантаженими DLL, а от `rmtree`
      видалив би з неї все незайняте — і зламав би працюючу копію на ходу.
      Тому спершу перейменування як пропуск, і лише потім видалення.
    """
    import shutil
    import sys
    import tempfile

    if not FROZEN:
        return 0
    current = getattr(sys, "_MEIPASS", "")
    removed = 0
    for folder in Path(tempfile.gettempdir()).glob("_MEI*"):
        if not folder.is_dir() or str(folder) == str(current):
            continue
        if not (folder / "core" / "locales" / "uk.json").exists():
            continue
        doomed = folder.with_name(folder.name + ".stale")
        try:
            folder.rename(doomed)
        except OSError:
            continue  # нею користується живий процес
        shutil.rmtree(doomed, ignore_errors=True)
        removed += 1
    if removed:
        log.info(f"Прибрано тек від колишніх запусків: {removed}")
    return removed


def forget_outcome() -> None:
    """Прибирає журнал підміни, щоб та сама новина не повторювалась щостарту."""
    APPLY_LOG.unlink(missing_ok=True)


async def fetch_manifest(
    session: aiohttp.ClientSession,
    url: str = UPDATE_MANIFEST_URL,
) -> Manifest:
    async with session.get(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
        max_field_size=MAX_UPDATE_HEADER_FIELD,
    ) as response:
        if response.status != 200:
            raise ValueError(f"манифест {response.status} з {url}")
        payload = json.loads(await response.text())
    verify_signature(payload)
    return read_manifest(payload, source=str(response.url))


async def download_item(session: aiohttp.ClientSession, item: FetchItem) -> None:
    item.dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = item.dest.with_suffix(item.dest.suffix + ".part")
    async with session.get(
        item.url, headers={"User-Agent": USER_AGENT},
        max_field_size=MAX_UPDATE_HEADER_FIELD,
    ) as response:
        if response.status != 200:
            raise ValueError(f"{response.status} для {item.spec.path}")
        with tmp.open("wb") as handle:
            async for chunk in response.content.iter_chunked(CHUNK):
                handle.write(chunk)
    digest = file_sha256(tmp)
    if digest != item.spec.digest:
        tmp.unlink(missing_ok=True)
        raise ValueError(
            f"хеш після завантаження {item.spec.path}: {digest} ≠ {item.spec.digest}"
        )
    tmp.replace(item.dest)


def signed_payload(payload: dict[str, Any]) -> bytes:
    """Канонічний JSON version+files. Підпис і url у підпис не входять."""
    files = sorted(
        (
            {
                "path": str(item["path"]),
                "sha256": str(item["sha256"]).lower(),
                "size": int(item["size"]),
            }
            for item in payload.get("files") or []
        ),
        key=lambda row: str(row["path"]),
    )
    body = {"files": files, "version": str(payload.get("version") or "")}
    return json.dumps(body, ensure_ascii=False, separators=(",", ":"),
                      sort_keys=True).encode("utf-8")


def sign_manifest(payload: dict[str, Any], private_hex: str) -> dict[str, Any]:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    key = Ed25519PrivateKey.from_private_bytes(bytes.fromhex(private_hex.strip()))
    signed = dict(payload)
    signed["signature"] = key.sign(signed_payload(payload)).hex()
    return signed


def verify_signature(payload: dict[str, Any]) -> None:
    """Перевіряє Ed25519. Без валідного підпису манифест не приймається ніде."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    raw = str(payload.get("signature") or "").strip()
    if not raw:
        raise ValueError("у манифесті немає підпису")
    try:
        signature = bytes.fromhex(raw)
        Ed25519PublicKey.from_public_bytes(MANIFEST_PUBLIC_KEY).verify(
            signature, signed_payload(payload),
        )
    except (ValueError, InvalidSignature) as error:
        raise ValueError("підпис манифесту недійсний") from error


def build_manifest(root: Path, version: str, files: Iterable[Path]) -> dict[str, Any]:
    entries: list[dict[str, Any]] = []
    for path in files:
        rel = path.relative_to(root)
        entries.append({
            "path": rel.as_posix(),
            "sha256": file_sha256(path),
            "size": path.stat().st_size,
        })
    entries.sort(key=lambda row: str(row["path"]))
    return {"version": version, "files": entries}


async def check_for_update(
    session: aiohttp.ClientSession,
    *,
    current: str = VERSION,
    root: Path | None = None,
    url: str = UPDATE_MANIFEST_URL,
) -> tuple[Manifest, list[FetchItem]] | None:
    manifest = await fetch_manifest(session, url)
    if not is_newer(manifest.version, current):
        log.info(f"Оновлення: {manifest.version} не новіша за {current}")
        return None
    items = plan_fetch(manifest, root or APP_DIR)
    return manifest, items


def can_apply() -> bool:
    return FROZEN
