"""Розклад за місцевим годинником ПК; незалежний від мережі та ручної паузи."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any


def parse_time(value: str) -> int:
    """HH:MM → хвилини від півночі. Не приймає мовчки виправлений час."""
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{2}:[0-9]{2}", value):
        raise ValueError("time")
    hour, minute = map(int, value.split(":"))
    if hour > 23 or minute > 59:
        raise ValueError("time")
    return hour * 60 + minute


@dataclass(frozen=True)
class FarmSchedule:
    enabled: bool
    days: frozenset[int]
    start: int
    end: int

    @classmethod
    def from_config(cls, value: Mapping[str, Any]) -> FarmSchedule:
        enabled = value.get("enabled", False)
        if type(enabled) is not bool:
            raise ValueError("enabled")
        days = value.get("days", list(range(7)))
        if not isinstance(days, list) or any(
            type(day) is not int or not 0 <= day <= 6 for day in days
        ):
            raise ValueError("days")
        if enabled and not days:
            raise ValueError("days")
        return cls(
            enabled,
            frozenset(days),
            parse_time(value.get("start", "08:00")),
            parse_time(value.get("end", "23:00")),
        )

    def allows(self, now: datetime) -> bool:
        if not self.enabled:
            return True
        day, minute = now.weekday(), now.hour * 60 + now.minute
        if self.start == self.end:
            # У формі це явно підписано як «ціла доба» вибраного дня.
            return day in self.days
        if self.start < self.end:
            return day in self.days and self.start <= minute < self.end
        # Нічний інтервал належить дню його початку, зокрема Нд → Пн.
        return (day in self.days and minute >= self.start) or (
            (day - 1) % 7 in self.days and minute < self.end
        )
