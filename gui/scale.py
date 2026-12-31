"""Одна міра на все вікно: масштаб екрана й шрифти.

Навіщо. У вікні живуть два набори віджетів, і вони по-різному розуміють число
в шрифті: для CustomTkinter 12 — це пікселі, для tk і ttk — пункти, які
система збільшує разом із масштабом екрана. На 125 % підписи в картках
виходили вдвічі дрібніші за рядки таблиці поруч.

Тут усі розміри задаються в умовних пікселях за масштабу 100 %. CustomTkinter
множить їх сам (`set_widget_scaling`), а для tk, ttk і Canvas множимо ми —
функціями `px` і `tk_face`.
"""
from __future__ import annotations

import sys
import tkinter as tk
import tkinter.font as tkfont

import customtkinter as ctk

_factor = 1.0
_strong = ("Segoe UI", "bold")


def factor_for(dpi: float) -> float:
    """Множник за щільністю екрана. Менше за 100 % не буває: текст стає нечитним."""
    return max(1.0, min(3.0, dpi / 96))


def use(root: tk.Tk) -> float:
    """Міряє екран і налаштовує обидва набори віджетів. Кликати до їх створення."""
    global _factor, _strong
    # Поза Windows щільність від Tk ненадійна (macOS завжди каже 72), а
    # масштабує там сама система.
    _factor = factor_for(root.winfo_fpixels("1i")) if sys.platform == "win32" else 1.0
    ctk.set_widget_scaling(_factor)
    ctk.set_window_scaling(_factor)
    ctk.ThemeManager.theme["CTkFont"]["family"] = "Segoe UI"
    # Напівжирне накреслення Tk бачить як окрему родину шрифту, і є воно не
    # всюди. Без перевірки система мовчки підставила б звичайний текст.
    if "Segoe UI Semibold" in tkfont.families(root):
        _strong = ("Segoe UI Semibold", "normal")
    else:
        _strong = ("Segoe UI", "bold")
    return _factor


def px(size: float) -> int:
    """Умовні пікселі → справжні. Лише для tk, ttk і Canvas."""
    return round(size * _factor)


def face(size: int, *, strong: bool = False) -> tuple[str, int, str]:
    """Шрифт для віджетів CustomTkinter."""
    family, weight = _strong if strong else ("Segoe UI", "normal")
    return family, size, weight


def tk_face(size: int, *, strong: bool = False) -> tuple[str, int, str]:
    """Той самий шрифт для tk, ttk і Canvas: від'ємний розмір означає пікселі."""
    family, weight = _strong if strong else ("Segoe UI", "normal")
    return family, -px(size), weight
