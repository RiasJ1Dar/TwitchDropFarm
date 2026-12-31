"""Своя тема оформлення: `theme.json` поруч із рештою стану.

Формат найпростіший із можливих — словник «ключ палітри → колір», і лише ті
ключі, які хочеться перевизначити:

    {"accent": "#ff8800", "card": "#101014"}

Решта береться з вбудованої теми. Файлу типово немає, і тоді нічого не
змінюється взагалі.

Чому так, а не повноцінні теми CustomTkinter. Ті описують кожен віджет окремо
й розсипаються при оновленні бібліотеки; тут же вісім кольорів, які й так
керують усім вікном. Людина міняє один рядок і бачить результат, не вивчаючи
чужий формат.

⚠️ Помилки тут **не ковтаються**. Крива тема — це файл, який людина щойно
писала руками, і мовчазне «нічого не сталось» залишило б її гадати, чи то
програма не бачить файл, чи то колір не такий. Кожна відхилена дрібниця
називається в журналі.
"""
from __future__ import annotations

import colorsys
import json
import logging
import re
from pathlib import Path

from gui.pulse import blend

log = logging.getLogger("TwitchDrops")

# `#rgb` не приймаємо навмисно: Tk його розуміє, але в шести знаках менше
# шансів помилитись, а різнобій у файлі читається гірше.
COLOUR = re.compile(r"^#[0-9a-fA-F]{6}$")

# Готові набори. Головний бар'єр був не у форматі, а в тому, що людина мусила
# вигадати дванадцять кольорів із нуля; тут вона обирає зі списку, а хто хоче
# своє — тисне «зберегти у файл» і править готове.
#
# Набір — це акцент, відтінок сірого (0–360) і наскільки той сірий кольоровий.
# Решту рахує `_family`, однаково для темної й світлої теми: описані руками
# темні набори у світлій темі давали темний текст на темній картці.
FAMILIES: dict[str, tuple[str, int, float]] = {
    "ocean": ("#4d7cff", 222, .30),
    "arctic": ("#5fb3d9", 205, .18),
    "teal": ("#1fb5a8", 176, .26),
    "forest": ("#3fae6a", 142, .20),
    "gold": ("#e0a526", 42, .16),
    "ember": ("#ff7a33", 18, .20),
    "cherry": ("#e5484d", 356, .18),
    "rose": ("#f0629a", 335, .18),
    "grape": ("#c661e0", 288, .24),
    "mono": ("#8a8a94", 240, .04),
    "midnight": ("#9147ff", 260, .10),
}


def _tone(hue: int, saturation: float, lightness: float) -> str:
    red, green, blue = colorsys.hls_to_rgb(hue / 360, lightness, saturation)
    return "#" + "".join(f"{round(c * 255):02x}" for c in (red, green, blue))


def _family(name: str, *, dark: bool) -> dict[str, str]:
    accent, hue, tint = FAMILIES[name]
    if dark:
        # «Північ» — для OLED: сторінка справді чорна, картки ледь світліші.
        deep = .055 if name != "midnight" else 0.0
        return {
            "accent": accent,
            "bg": _tone(hue, tint, deep), "page": _tone(hue, tint, deep),
            "card": _tone(hue, tint, deep + .04), "alt": _tone(hue, tint, deep + .085),
            "line": _tone(hue, tint, deep + .13), "hover": blend(accent, "#000000", .72),
            "fg": _tone(hue, tint, .94), "muted": _tone(hue, tint * .6, .67),
        }
    accent = legible(accent, "#ffffff")
    return {
        "accent": accent,
        "bg": _tone(hue, tint, .955), "page": _tone(hue, tint, .955),
        "card": "#ffffff", "alt": _tone(hue, tint, .935),
        "line": _tone(hue, tint, .87), "hover": blend(accent, "#ffffff", .85),
        "fg": _tone(hue, tint, .12), "muted": _tone(hue, tint * .6, .39),
    }


def contrast_ratio(first: str, second: str) -> float:
    """Контраст sRGB за WCAG; тема вже перевірила формат #rrggbb."""
    def luminance(colour: str) -> float:
        channels = [int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        linear = [c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4
                  for c in channels]
        return sum(c * weight for c, weight in zip(linear, (.2126, .7152, .0722), strict=True))

    left, right = sorted((luminance(first), luminance(second)))
    return (right + .05) / (left + .05)


def readable_text(background: str, preferred: str = "#ffffff") -> str:
    """Зберігає колір теми, якщо напис досягає контрасту 4.5:1."""
    if contrast_ratio(background, preferred) >= 4.5:
        return preferred
    return max(("#ffffff", "#000000"), key=lambda colour: contrast_ratio(background, colour))


def legible(colour: str, background: str) -> str:
    """Той самий відтінок, підтягнутий до контрасту 4.5:1 на цьому тлі.

    Акцент підібраний під білий напис на ньому. Як колір самого тексту він на
    темній картці затемний, а в наборах і у своїй темі буває яким завгодно,
    тож рахуємо, а не підбираємо другий колір руками.
    """
    target = max(("#ffffff", "#000000"), key=lambda c: contrast_ratio(background, c))
    for step in range(21):
        shade = blend(colour, target, step / 20)
        if contrast_ratio(shade, background) >= 4.5:
            return shade
    return target


def preset(name: str, *, dark: bool = True) -> dict[str, str]:
    """Кольори набору. Невідома назва — вбудована тема, без скарг у журнал:
    у файлі налаштувань може лежати що завгодно, і це не привід шуміти."""
    return _family(name, dark=dark) if name in FAMILIES else {}


# Порожній ключ — вбудована тема, як була.
PRESETS: dict[str, dict[str, str]] = {
    "": {}, **{name: preset(name) for name in FAMILIES}}


def read_overrides(path: Path, allowed: frozenset[str]) -> dict[str, str]:
    """Читає тему з файлу. Повертає лише зрозумілі й дійсні кольори.

    `allowed` — які ключі взагалі має сенс перевизначати; усе інше відкидаємо,
    щоб одруківка в назві не виглядала як «тема не працює».
    """
    try:
        body = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeDecodeError) as error:
        log.warning(f"Тему не прочитано ({type(error).__name__}: {error})")
        return {}
    except json.JSONDecodeError as error:
        log.warning(f"Тема {path.name} не є коректним JSON: {error}")
        return {}

    if not isinstance(body, dict):
        log.warning(f"Тема {path.name} має бути об'єктом виду "
                    f"{{\"accent\": \"#ff8800\"}}, а не {type(body).__name__}")
        return {}

    good: dict[str, str] = {}
    for key, value in body.items():
        if key not in allowed:
            log.warning(f"Тема: ключ «{key}» невідомий, пропускаю. "
                        f"Можна задавати: {', '.join(sorted(allowed))}")
            continue
        if not isinstance(value, str) or not COLOUR.match(value):
            log.warning(f"Тема: «{key}» — не колір виду #rrggbb, пропускаю: {value!r}")
            continue
        good[key] = value.lower()
    if good:
        log.info(f"Тему застосовано, змінено кольорів: {len(good)}")
    return good


def blended(base: dict[str, str], overrides: dict[str, str]) -> dict[str, str]:
    """Вбудована палітра, поверх якої лягли кольори з теми."""
    return {**base, **{k: v for k, v in overrides.items() if k in base}}


def export(path: Path, palette: dict[str, str], cards: dict[str, str]) -> bool:
    """Записує поточні кольори у файл, щоб було з чого починати свою тему.

    Головний бар'єр для «зроби свою тему» — не формат, а порожній аркуш:
    дванадцять ключів треба звідкись узяти. Тут людина отримує їх усі, вже з
    робочими значеннями, і править те, що хоче.
    """
    body = {**palette, **cards}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(dict(sorted(body.items())), ensure_ascii=False, indent=2)
            + "\n",
            encoding="utf-8",
        )
    except OSError as error:
        log.warning(f"Тему не збережено ({type(error).__name__}: {error})")
        return False
    log.info(f"Тему збережено: {path}")
    return True
