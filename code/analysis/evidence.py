from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Iterable, Optional

from code.analysis import cutoff
from code.io.catalog import Catalog
from code.models import Delivery, OutcomeReport, SecondaryReport


@dataclass
class Aggregate:
    value: Optional[float]
    status: str
    source_ids: list[str] = field(default_factory=list)
    pending_ids: list[str] = field(default_factory=list)
    excluded_ids: list[str] = field(default_factory=list)
    per_delivery: list[dict] = field(default_factory=list)
    numerator: Optional[int] = None
    denominator: Optional[int] = None
    state: str = ""


def _latest(records: list, as_of: date):
    visible = [r for r in records if cutoff.is_visible(r.reported_on, as_of)]
    visible.sort(key=lambda r: (r.reported_on, r.settles_on or date.min, r.report_id))
    return visible[-1] if visible else None


def outcome_for_deliveries(
    deliveries: Iterable[Delivery],
    catalog: Catalog,
    success_event: str,
    as_of: date,
) -> Aggregate:
    total = 0
    statuses: list[str] = []
    source_ids: list[str] = []
    pending_ids: list[str] = []
    excluded_ids: list[str] = []
    per_delivery: list[dict] = []

    for delivery in deliveries:
        records = [
            r
            for r in catalog.outcomes_by_delivery.get(delivery.delivery_id, [])
            if r.event == success_event and (r.stage is None or r.stage == "outcome")
        ]
        excluded_ids.extend(
            r.report_id for r in records if not cutoff.is_visible(r.reported_on, as_of)
        )
        chosen: Optional[OutcomeReport] = _latest(records, as_of)
        if chosen is None:
            statuses.append(cutoff.UNAVAILABLE)
            per_delivery.append(
                {
                    "delivery_id": delivery.delivery_id,
                    "event": success_event,
                    "count": None,
                    "status": cutoff.UNAVAILABLE,
                    "report_id": None,
                }
            )
            continue
        present = chosen.count is not None
        status = cutoff.status_for(chosen.reported_on, chosen.settles_on, present, as_of)
        statuses.append(status)
        source_ids.append(chosen.report_id)
        if status == cutoff.PENDING:
            pending_ids.append(chosen.report_id)
        if present:
            total += int(chosen.count)
        per_delivery.append(
            {
                "delivery_id": delivery.delivery_id,
                "event": success_event,
                "count": chosen.count,
                "status": status,
                "report_id": chosen.report_id,
                "reported_on": chosen.reported_on.isoformat() if chosen.reported_on else None,
                "settles_on": chosen.settles_on.isoformat() if chosen.settles_on else None,
            }
        )

    status = cutoff.combine_statuses(statuses)
    value = None if status in (cutoff.PENDING, cutoff.UNAVAILABLE) else float(total)
    return Aggregate(
        value=value,
        status=status,
        source_ids=source_ids,
        pending_ids=pending_ids,
        excluded_ids=excluded_ids,
        per_delivery=per_delivery,
        numerator=total if status != cutoff.UNAVAILABLE else None,
        state="confirmed_outcomes" if status == cutoff.CONFIRMED else status,
    )


def secondary_for_deliveries(
    deliveries: Iterable[Delivery],
    catalog: Catalog,
    metric: str,
    as_of: date,
) -> Aggregate:
    numerator = 0
    denominator = 0
    statuses: list[str] = []
    source_ids: list[str] = []
    pending_ids: list[str] = []
    excluded_ids: list[str] = []
    per_delivery: list[dict] = []

    for delivery in deliveries:
        records = [
            r
            for r in catalog.secondary_by_delivery.get(delivery.delivery_id, [])
            if r.metric == metric
        ]
        excluded_ids.extend(
            r.report_id for r in records if not cutoff.is_visible(r.reported_on, as_of)
        )
        chosen: Optional[SecondaryReport] = _latest(records, as_of)
        if chosen is None:
            statuses.append(cutoff.UNAVAILABLE)
            per_delivery.append(
                {
                    "delivery_id": delivery.delivery_id,
                    "metric": metric,
                    "numerator": None,
                    "denominator": None,
                    "status": cutoff.UNAVAILABLE,
                    "report_id": None,
                }
            )
            continue
        present = chosen.numerator is not None and (chosen.denominator or 0) > 0
        status = cutoff.status_for(chosen.reported_on, chosen.settles_on, present, as_of)
        statuses.append(status)
        source_ids.append(chosen.report_id)
        if status == cutoff.PENDING:
            pending_ids.append(chosen.report_id)
        if present:
            numerator += int(chosen.numerator)
            denominator += int(chosen.denominator)
        per_delivery.append(
            {
                "delivery_id": delivery.delivery_id,
                "metric": metric,
                "numerator": chosen.numerator,
                "denominator": chosen.denominator,
                "window_days": chosen.window_days,
                "status": status,
                "report_id": chosen.report_id,
                "reported_on": chosen.reported_on.isoformat() if chosen.reported_on else None,
                "settles_on": chosen.settles_on.isoformat() if chosen.settles_on else None,
            }
        )

    status = cutoff.combine_statuses(statuses)
    rate = None
    if status not in (cutoff.PENDING, cutoff.UNAVAILABLE) and denominator > 0:
        rate = numerator / denominator * 100.0
    return Aggregate(
        value=rate,
        status=status,
        source_ids=source_ids,
        pending_ids=pending_ids,
        excluded_ids=excluded_ids,
        per_delivery=per_delivery,
        numerator=numerator if status != cutoff.UNAVAILABLE else None,
        denominator=denominator if status != cutoff.UNAVAILABLE else None,
        state="rate_percent" if status == cutoff.CONFIRMED else status,
    )
