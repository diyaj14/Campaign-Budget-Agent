from __future__ import annotations

import re
from typing import Optional

from code.analysis import evidence, metrics
from code.io.catalog import Catalog
from code.models import Delivery, Request
from code.io.parse import round2


def _arm_spend(deliveries: list[Delivery]) -> float:
    return sum(float(delivery.spend_usd or 0.0) for delivery in deliveries)


VIDEO_SUFFIXES = (".mp4", ".mov", ".m4v", ".webm")


def _arm_label(
    deliveries: list[Delivery],
    changed_element: Optional[str],
    catalog: Catalog,
    fallback: str,
) -> str:
    has_video = False
    for delivery in deliveries:
        ad = catalog.ads.get(delivery.ad_id)
        if ad is not None and (ad.media_path or "").lower().endswith(VIDEO_SUFFIXES):
            has_video = True
            break
    if has_video:
        return "video"
    text = (changed_element or "").lower()
    if "text" in text:
        return "text"
    if "video" in text:
        return "video"
    return fallback


def held_fixed_list(text: Optional[str]) -> list[str]:
    if not text:
        return []
    cleaned = re.sub(r"^both arms shared\s*", "", text.strip(), flags=re.IGNORECASE)
    cleaned = cleaned.split(". ")[0].rstrip(".")
    cleaned = cleaned.replace("total arm spend", "spend")
    parts = re.split(r",\s*|\s+and\s+", cleaned)
    result: list[str] = []
    for part in parts:
        item = part.strip(" .;:")
        item = re.sub(r"^and\s+", "", item, flags=re.IGNORECASE)
        item = re.sub(r"\s+", " ", item)
        if item and item.lower() not in {"", "dates"}:
            result.append(item)
    return result


def _percent(value: Optional[float]) -> str:
    if value is None:
        return "an unavailable rate"
    return f"{round2(value):g}%"


def _cost(value: Optional[float]) -> str:
    if value is None:
        return "an unavailable cost"
    return f"${round2(value):g}"


def analyzed_comparisons(
    request: Request,
    case_deliveries: list[Delivery],
    catalog: Catalog,
) -> list[dict]:
    by_delivery = {delivery.delivery_id: delivery for delivery in case_deliveries}
    records = []
    for delivery in case_deliveries:
        for record in catalog.ab_tests_by_delivery.get(delivery.delivery_id, []):
            if record.reported_on is not None and record.reported_on <= request.as_of:
                records.append(record)
    if not records:
        return []

    grouped: dict[str, dict[str, list[Delivery]]] = {}
    meta: dict[str, list] = {}
    for record in records:
        delivery = by_delivery.get(record.delivery_id)
        if delivery is None:
            continue
        grouped.setdefault(record.comparison_id, {}).setdefault(record.arm_id, []).append(delivery)
        meta.setdefault(record.comparison_id, []).append(record)

    output: list[dict] = []
    for comparison_id, arms in grouped.items():
        if len(arms) < 2:
            continue
        arm_results: dict[str, dict] = {}
        arm_order: list[str] = []
        labels: dict[str, str] = {}
        for arm_id, deliveries in arms.items():
            outcomes = evidence.outcome_for_deliveries(
                deliveries, catalog, request.success_event, request.as_of
            )
            secondary = evidence.secondary_for_deliveries(
                deliveries, catalog, request.secondary_metric, request.as_of
            )
            spend = _arm_spend(deliveries)
            primary = metrics.primary_value(
                request.objective,
                spend,
                int(outcomes.value or 0) if outcomes.value is not None else None,
                request.outcome_value_usd,
                request.incentive_cost_usd,
            )
            first_record = next(
                (r for r in meta[comparison_id] if r.arm_id == arm_id), None
            )
            labels[arm_id] = _arm_label(
                deliveries,
                first_record.changed_element if first_record else None,
                catalog,
                arm_id,
            )
            arm_results[arm_id] = {
                "primary_value": primary,
                "outcomes": outcomes.value,
                "secondary_value": secondary.value,
                "secondary_status": secondary.status,
                "spend_usd": spend,
            }
            arm_order.append(arm_id)

        if len(arm_results) < 2:
            continue
        ordered = sorted(arm_order)
        first, second = ordered[0], ordered[1]
        first_label = labels.get(first, first)
        second_label = labels.get(second, second)
        if {first_label, second_label} == {"video", "text"}:
            varied = ["video attached versus text only"]
        else:
            varied = [f"{first_label} versus {second_label}"]
        held_fixed = held_fixed_list(meta[comparison_id][0].held_fixed)

        def describe(arm_id: str) -> str:
            result = arm_results[arm_id]
            status = result["secondary_status"]
            secondary_value = result["secondary_value"]
            limit = request.secondary_limit_pct
            operator = request.secondary_operator
            label = labels.get(arm_id, arm_id)
            display = label.capitalize() if label in {"video", "text"} else label
            outcomes = result["outcomes"]
            outcomes_text = (
                f"{int(outcomes)}" if outcomes is not None and float(outcomes).is_integer()
                else f"{outcomes}" if outcomes is not None
                else "an unavailable number of"
            )
            if status == "pending":
                secondary_text = (
                    f"its {request.secondary_metric} was still pending at the cutoff"
                )
            elif secondary_value is None:
                secondary_text = f"its {request.secondary_metric} was unavailable"
            else:
                passed = metrics.compare(operator, secondary_value, limit)
                secondary_text = (
                    f"its {request.secondary_metric} was {_percent(secondary_value)}, "
                    f"which {'met' if passed else 'missed'} the {operator}{limit:g}% limit"
                )
            return (
                f"{display} cost {_cost(result['primary_value'])} per outcome from "
                f"{outcomes_text} qualifying outcomes; {secondary_text}."
            )

        finding = " ".join(describe(arm_id) for arm_id in ordered)
        output.append(
            {
                "status": "analyzed",
                "comparison_id": comparison_id,
                "arms": ordered,
                "varied": varied,
                "held_fixed": held_fixed,
                "finding": finding,
            }
        )
    return output


def proposed_comparison(
    creative_recommendations: list[dict],
    request: Request,
    region: Optional[str],
) -> list[dict]:
    if not creative_recommendations:
        return []
    recommendation = creative_recommendations[0]
    held_fixed = []
    if region:
        held_fixed.append(f"{region} audience")
    held_fixed.extend(["copy", "CTA", "offer", "placement"])
    secondary_clause = (
        f"the {request.secondary_metric} stays {request.secondary_operator} "
        f"{request.secondary_limit_pct:g}%"
    )
    if request.objective == "cost_per_outcome":
        primary_clause = "the edit lowers cost per qualifying outcome"
    elif request.objective == "net_value":
        primary_clause = "the edit raises net value"
    else:
        primary_clause = "the edit raises confirmed qualifying outcomes"
    return [
        {
            "status": "proposed",
            "comparison_id": None,
            "arms": ["current opening", "recommended opening"],
            "varied": ["opening scene"],
            "held_fixed": held_fixed,
            "decision_rule": (
                f"Switch if {primary_clause} and {secondary_clause} after both arms settle."
            ),
        }
    ]
