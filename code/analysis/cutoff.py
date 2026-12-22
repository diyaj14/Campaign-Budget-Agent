from __future__ import annotations

from datetime import date
from typing import Optional

CONFIRMED = "confirmed"
PENDING = "pending"
PARTIAL = "partial_window"
UNAVAILABLE = "unavailable"


def is_visible(reported_on: Optional[date], as_of: date) -> bool:
    return reported_on is not None and reported_on <= as_of


def status_for(
    reported_on: Optional[date],
    settles_on: Optional[date],
    value_present: bool,
    as_of: date,
) -> str:
    """Classify a record against the inclusive evidence cutoff."""
    if not is_visible(reported_on, as_of):
        return UNAVAILABLE
    if not value_present:
        if settles_on is not None and settles_on > as_of:
            return PENDING
        return UNAVAILABLE
    if settles_on is not None and settles_on > as_of:
        return PARTIAL
    return CONFIRMED


def combine_statuses(statuses: list[str]) -> str:
    if not statuses:
        return UNAVAILABLE
    if PENDING in statuses:
        return PENDING
    if PARTIAL in statuses:
        return PARTIAL
    if all(status == CONFIRMED for status in statuses):
        return CONFIRMED
    return UNAVAILABLE


def visible_reason(reported_on: Optional[date], as_of: date) -> str:
    if reported_on is None:
        return f"No publication date; unusable at cutoff {as_of.isoformat()}."
    if reported_on > as_of:
        return f"Published {reported_on.isoformat()} after cutoff {as_of.isoformat()}."
    return f"Published {reported_on.isoformat()}, visible at cutoff {as_of.isoformat()}."
