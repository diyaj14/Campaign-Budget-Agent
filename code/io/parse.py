from __future__ import annotations

from datetime import date
from typing import Any, Optional


def clean(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, str):
        value = value.strip()
        if value == "":
            return None
    return value


def to_text(value: Any) -> Optional[str]:
    value = clean(value)
    return None if value is None else str(value)


def to_float(value: Any) -> Optional[float]:
    value = clean(value)
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def to_int(value: Any) -> Optional[int]:
    value = clean(value)
    if value is None:
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def to_bool(value: Any) -> Optional[bool]:
    value = clean(value)
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    try:
        return bool(int(float(str(value))))
    except (TypeError, ValueError):
        return None


def to_date(value: Any) -> Optional[date]:
    value = clean(value)
    if value is None:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def round2(value: Optional[float]) -> Optional[float]:
    if value is None:
        return None
    return round(float(value) + 0.0, 2)


def number_out(value: Optional[float]) -> Optional[float | int]:
    if value is None:
        return None
    rounded = round(float(value), 2)
    if rounded.is_integer():
        return int(rounded)
    return rounded
