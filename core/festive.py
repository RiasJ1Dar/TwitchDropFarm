"""Коли вікно й панель одягають новорічне: одне правило на обох."""
from __future__ import annotations

from datetime import date, datetime

# Від 20 грудня до 10 січня включно: (місяць, день).
START = (12, 20)
END = (1, 10)


def season(today: date | None = None) -> bool:
    # Свято настає за годинником людини, а не за UTC.
    today = today or datetime.now().astimezone().date()
    day = (today.month, today.day)
    return day >= START or day <= END
