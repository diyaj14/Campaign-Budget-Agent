from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Optional

from code.analysis import eligibility, evidence, metrics
from code.analysis.cutoff import UNAVAILABLE
from code.io.catalog import Catalog
from code.io.parse import number_out, round2
from code.models import Ad, Brief, Delivery, Request, Scope


PER_AD_VALUE = re.compile(
    r"\$([0-9]+(?:\.[0-9]+)?)\s+per\s+qualifying\s+(?:unit|order)\s+for\s+(ad_[0-9]+)",
    re.IGNORECASE,
)
ALT_AD_VALUE = re.compile(
    r"\$([0-9]+(?:\.[0-9]+)?)\s+for\s+(ad_[0-9]+)",
    re.IGNORECASE,
)
PROJECTION_HINTS = ("whole qualifying outcomes", "full-budget alternative")
VIDEO_SUFFIXES = (".mp4", ".mov", ".m4v", ".webm")


@dataclass
class Candidate:
    ad: Ad
    scope: Scope
    deliveries: list[Delivery]
    spend: float
    outcomes: evidence.Aggregate
    secondary: evidence.Aggregate
    primary: Optional[float]
    primary_status: str
    secondary_status: str
    meets_limit: Optional[bool]
    cap: Optional[float]
    cap_sources: list[str] = field(default_factory=list)
    limit_id: Optional[str] = None
    exclusion_reasons: list[str] = field(default_factory=list)
    unit_value: Optional[float] = None

    @property
    def key(self) -> tuple[str, str]:
        return (self.scope.scope_id, self.ad.ad_id)

    @property
    def fundable(self) -> bool:
        return not self.exclusion_reasons


def parse_per_ad_values(question: str) -> dict[str, float]:
    values: dict[str, float] = {}
    for match in PER_AD_VALUE.finditer(question or ""):
        values[match.group(2)] = float(match.group(1))
    for match in ALT_AD_VALUE.finditer(question or ""):
        values.setdefault(match.group(2), float(match.group(1)))
    return values


def _group_deliveries(deliveries: list[Delivery]) -> dict[str, list[Delivery]]:
    grouped: dict[str, list[Delivery]] = {}
    for delivery in deliveries:
        grouped.setdefault(delivery.ad_id, []).append(delivery)
    return grouped


def _status_label(aggregate: evidence.Aggregate) -> str:
    return aggregate.status


def build_candidates(
    request: Request,
    catalog: Catalog,
    brief: Optional[Brief],
    per_ad_values: dict[str, float],
) -> list[Candidate]:
    scopes = catalog.scopes_by_case.get(request.case_id, [])
    candidates: list[Candidate] = []
    for scope in scopes:
        scope_deliveries = catalog.deliveries_by_scope.get(scope.scope_id, [])
        for ad_id, deliveries in _group_deliveries(scope_deliveries).items():
            ad = catalog.ads.get(ad_id)
            if ad is None:
                continue
            spend = sum(float(delivery.spend_usd or 0.0) for delivery in deliveries)
            outcomes = evidence.outcome_for_deliveries(
                deliveries, catalog, request.success_event, request.as_of
            )
            secondary = evidence.secondary_for_deliveries(
                deliveries, catalog, request.secondary_metric, request.as_of
            )
            unit_value = (
                request.outcome_value_usd
                if request.outcome_value_usd is not None
                else per_ad_values.get(ad.ad_id)
            )
            outcome_count = (
                int(outcomes.value) if outcomes.value is not None else None
            )
            primary = metrics.primary_value(
                request.objective,
                spend,
                outcome_count,
                unit_value,
                request.incentive_cost_usd,
            )
            primary_status = outcomes.status
            if request.objective == "net_value":
                if unit_value is None:
                    primary_status = UNAVAILABLE
                elif outcomes.status == "confirmed" and primary is None:
                    primary_status = UNAVAILABLE
            elif outcomes.status == "confirmed" and primary is None:
                primary_status = UNAVAILABLE
            meets_limit: Optional[bool] = None
            if secondary.status == "confirmed" and secondary.value is not None:
                meets_limit = metrics.compare(
                    request.secondary_operator,
                    secondary.value,
                    request.secondary_limit_pct,
                )
            cap_info = eligibility.resolve_cap(
                scope, catalog, ad.ad_id, request.as_of
            )
            candidate = Candidate(
                ad=ad,
                scope=scope,
                deliveries=deliveries,
                spend=spend,
                outcomes=outcomes,
                secondary=secondary,
                primary=primary,
                primary_status=primary_status,
                secondary_status=secondary.status,
                meets_limit=meets_limit,
                cap=cap_info["cap_usd"],
                cap_sources=cap_info["cap_sources"],
                limit_id=(
                    cap_info["limit"].limit_id if cap_info["limit"] is not None else None
                ),
                unit_value=unit_value,
            )
            _add_exclusions(request, candidate)
            candidates.append(candidate)
    candidates.sort(key=lambda item: item.key)
    return candidates


def _add_exclusions(request: Request, candidate: Candidate) -> None:
    if candidate.ad.ad_source != "campaign":
        candidate.exclusion_reasons.append(
            f"ad_source={candidate.ad.ad_source or 'unknown'} is benchmark-only"
        )
    if candidate.ad.campaign_id != request.campaign_id:
        candidate.exclusion_reasons.append(
            f"ad belongs to {candidate.ad.campaign_id}, not {request.campaign_id}"
        )
    if candidate.scope.eligible is not True:
        candidate.exclusion_reasons.append("scope is not eligible")
    if candidate.primary_status != "confirmed":
        candidate.exclusion_reasons.append(
            f"primary metric {candidate.primary_status}"
        )
    if candidate.secondary_status == "pending":
        candidate.exclusion_reasons.append("secondary metric pending at cutoff")
    elif candidate.secondary_status != "confirmed":
        candidate.exclusion_reasons.append(
            f"secondary metric {candidate.secondary_status}"
        )
    elif candidate.meets_limit is False:
        candidate.exclusion_reasons.append(
            f"secondary {candidate.secondary.value:.2f}% violates limit "
            f"{request.secondary_operator}{request.secondary_limit_pct:g}%"
        )
    if (candidate.outcomes.value or 0) <= 0:
        candidate.exclusion_reasons.append("no confirmed qualifying outcomes")
    if (
        request.objective == "net_value"
        and candidate.primary is not None
        and candidate.primary <= 0
    ):
        candidate.exclusion_reasons.append("net value is not positive")
    if candidate.cap is not None and candidate.cap <= 0:
        candidate.exclusion_reasons.append("no remaining spend cap")


def _projection_mode(question: str) -> bool:
    lowered = (question or "").lower()
    return any(hint in lowered for hint in PROJECTION_HINTS)


def _projected_primary(
    request: Request, candidate: Candidate, amount: float
) -> Optional[float]:
    if candidate.spend <= 0 or candidate.outcomes.value is None:
        return None
    projected = math.floor(
        float(candidate.outcomes.value) / candidate.spend * amount
    )
    return metrics.primary_value(
        request.objective,
        amount,
        projected,
        candidate.unit_value,
        request.incentive_cost_usd,
    )


def _efficiency(request: Request, candidate: Candidate, projected: bool) -> tuple:
    if projected:
        cap = candidate.cap if candidate.cap is not None else request.budget_usd
        amount = min(request.budget_usd, cap)
        value = _projected_primary(request, candidate, amount)
        if value is None:
            return (1, 0.0)
        if request.objective == "cost_per_outcome":
            return (0, value)
        if request.objective == "net_value":
            return (0, -value)
        return (0, -value)
    return metrics.efficiency_key(
        request.objective,
        candidate.primary,
        candidate.spend,
        int(candidate.outcomes.value) if candidate.outcomes.value is not None else None,
    )


def allocate(
    request: Request, candidates: list[Candidate]
) -> tuple[list[dict], float]:
    fundable = [candidate for candidate in candidates if candidate.fundable]
    projected = _projection_mode(request.question)
    if not fundable:
        return [], round2(request.budget_usd)

    if projected:
        ordered = sorted(fundable, key=lambda item: _efficiency(request, item, True))
        best = ordered[0]
        cap = best.cap if best.cap is not None else request.budget_usd
        amount = round2(min(request.budget_usd, cap)) or 0.0
        projected_value = _projected_primary(request, best, amount)
        if amount <= 0 or projected_value is None:
            return [], round2(request.budget_usd)
        if request.objective == "net_value" and projected_value <= 0:
            return [], round2(request.budget_usd)
        return (
            [
                {
                    "ad_variant_id": best.ad.ad_id,
                    "scope": {"scope_id": best.scope.scope_id},
                    "allocation_usd": number_out(amount),
                    "cap_usd": number_out(best.cap),
                    "cap_sources": best.cap_sources,
                }
            ],
            round2(request.budget_usd - amount),
        )

    by_scope: dict[str, list] = {}
    for candidate in fundable:
        by_scope.setdefault(candidate.scope.scope_id, []).append(candidate)
    for group in by_scope.values():
        group.sort(key=lambda item: _efficiency(request, item, False))

    winners = [group[0] for group in by_scope.values()]
    winners.sort(key=lambda item: _efficiency(request, item, False))

    remaining = float(request.budget_usd)
    used_scope: dict[str, float] = {}
    allocations: list[dict] = []

    def _place(candidate) -> None:
        nonlocal remaining
        scope_id = candidate.scope.scope_id
        scope_cap = candidate.scope.max_spend_usd
        scope_left = (
            None
            if scope_cap is None
            else max(0.0, float(scope_cap) - used_scope.get(scope_id, 0.0))
        )
        if scope_left is not None and scope_left <= 0:
            return
        if candidate.cap is not None:
            amount = min(float(candidate.cap), remaining)
            if scope_left is not None:
                amount = min(amount, scope_left)
        else:
            amount = remaining if scope_left is None else min(remaining, scope_left)
        amount = round2(amount)
        if amount <= 0:
            return
        allocations.append(
            {
                "ad_variant_id": candidate.ad.ad_id,
                "scope": {"scope_id": scope_id},
                "allocation_usd": number_out(amount),
                "cap_usd": number_out(candidate.cap),
                "cap_sources": candidate.cap_sources,
            }
        )
        used_scope[scope_id] = used_scope.get(scope_id, 0.0) + amount
        remaining = round2(remaining - amount)

    for winner in winners:
        if remaining <= 0:
            break
        _place(winner)

    for scope_id, group in by_scope.items():
        if remaining <= 0:
            break
        scope_cap = group[0].scope.max_spend_usd
        if scope_cap is None:
            continue
        if used_scope.get(scope_id, 0.0) >= float(scope_cap) - 1e-9:
            continue
        for candidate in group[1:]:
            if remaining <= 0:
                break
            if used_scope.get(scope_id, 0.0) >= float(scope_cap) - 1e-9:
                break
            if candidate.cap is not None and float(candidate.cap) <= 0:
                continue
            _place(candidate)

    allocations.sort(
        key=lambda item: (item["scope"]["scope_id"], item["ad_variant_id"])
    )
    return allocations, round2(max(0.0, remaining))


def _decision_metrics(request: Request, candidates: list[Candidate]) -> list[dict]:
    rows: list[dict] = []
    for candidate in candidates:
        if candidate.scope.eligible is False:
            continue
        count = int(candidate.outcomes.value) if candidate.outcomes.value is not None else None
        row = {
            "ad_variant_id": candidate.ad.ad_id,
            "scope": {"scope_id": candidate.scope.scope_id},
            "spend_usd": round2(candidate.spend),
            "qualifying_outcomes": count,
            "primary": {
                "name": request.objective,
                "unit": metrics.unit_for(request.objective),
                "value": round2(candidate.primary),
                "status": candidate.primary_status,
            },
            "secondary": {
                "name": request.secondary_metric,
                "unit": "percent",
                "value": round2(candidate.secondary.value),
                "status": candidate.secondary_status,
                "operator": request.secondary_operator,
                "limit": number_out(request.secondary_limit_pct),
                "meets_limit": candidate.meets_limit,
            },
        }
        rows.append(row)
    return rows


def _evidence_refs(
    request: Request,
    candidates: list[Candidate],
    allocations: list[dict],
    analyzed: list[dict],
    creative_recs: list[dict],
    catalog: Catalog,
) -> list[dict]:
    refs: list[dict] = []
    seen: set[tuple[str, str]] = set()

    def add(source_id: str, detail: str) -> None:
        if not source_id:
            return
        key = (source_id, detail)
        if key in seen:
            return
        seen.add(key)
        refs.append({"source_id": source_id, "detail": detail})

    add(
        request.case_id,
        f"Budget ${request.budget_usd:g}, evidence cutoff {request.as_of.isoformat()}, "
        f"objective {request.objective}, secondary limit "
        f"{request.secondary_operator}{request.secondary_limit_pct:g}%.",
    )
    for scope_id in sorted({candidate.scope.scope_id for candidate in candidates}):
        scope = catalog.scope_by_id[scope_id]
        cap = scope.max_spend_usd
        add(
            scope_id,
            f"{scope.region or scope.country or 'scope'} scope; "
            f"eligible={scope.eligible}; "
            f"scope cap {'$%g' % cap if cap is not None else 'none'}.",
        )
    for candidate in candidates:
        for report in candidate.outcomes.per_delivery:
            if report.get("report_id") and report.get("count") is not None:
                add(
                    report["report_id"],
                    f"{report['event']} = {report['count']} for {candidate.ad.ad_id} "
                    f"({candidate.scope.scope_id}, delivery {report['delivery_id']}).",
                )
            elif report.get("report_id"):
                add(
                    report["report_id"],
                    f"{report['event']} status {report['status']} for "
                    f"{candidate.ad.ad_id} ({candidate.scope.scope_id}).",
                )
        for report in candidate.secondary.per_delivery:
            if report.get("report_id") and report.get("numerator") is not None:
                denominator = report.get("denominator") or 0
                rate = (
                    report["numerator"] / denominator * 100 if denominator else None
                )
                add(
                    report["report_id"],
                    f"{report['metric']} {report['numerator']}/{denominator}"
                    f"{' = %.2f%%' % rate if rate is not None else ''} for "
                    f"{candidate.ad.ad_id} ({candidate.scope.scope_id}).",
                )
            elif report.get("report_id"):
                add(
                    report["report_id"],
                    f"{report['metric']} status {report['status']} for "
                    f"{candidate.ad.ad_id} ({candidate.scope.scope_id}).",
                )
        if candidate.limit_id:
            add(
                candidate.limit_id,
                f"{candidate.ad.ad_id} in {candidate.scope.scope_id} limited to "
                f"${candidate.cap if candidate.cap is not None else 0:g}.",
            )
        for delivery in candidate.deliveries:
            add(
                delivery.delivery_id,
                f"{candidate.ad.ad_id} ran in {candidate.scope.scope_id} on "
                f"{delivery.delivery_date.isoformat() if delivery.delivery_date else 'unknown'}; "
                f"${delivery.spend_usd or 0:g} spend, {delivery.impressions or 0} impressions, "
                f"{delivery.clicks or 0} clicks.",
            )
    for comparison in analyzed:
        add(
            comparison["comparison_id"],
            f"Completed comparison: {comparison['finding']}",
        )
    for recommendation in creative_recs:
        add(
            recommendation["source_id"],
            f"{recommendation['element']} at {recommendation['reference']} supports the proposed edit.",
        )
    for allocation in allocations:
        add(
            allocation["scope"]["scope_id"],
            f"Allocated ${allocation['allocation_usd']} to "
            f"{allocation['ad_variant_id']}.",
        )
    return refs


def _trace(
    request: Request,
    brief: Optional[Brief],
    candidates: list[Candidate],
    allocations: list[dict],
    unallocated: float,
    analyzed: list[dict],
    creative_recs: list[dict],
    proposed: list[dict],
    decision_metrics: list[dict],
) -> dict:
    return {
        "case_id": request.case_id,
        "campaign_id": request.campaign_id,
        "question": request.question,
        "as_of": request.as_of.isoformat(),
        "decision_deadline": (
            request.decision_deadline.isoformat() if request.decision_deadline else None
        ),
        "brief": (
            {
                "campaign_id": brief.campaign_id,
                "brand": brief.brand,
                "total_budget_usd": brief.total_budget_usd,
                "testing_allowance_usd": brief.testing_allowance_usd,
                "source_path": brief.source_path,
            }
            if brief
            else None
        ),
        "evidence": {
            "scopes": [
                {
                    "scope_id": scope.scope_id,
                    "region": scope.region,
                    "audience": scope.audience,
                    "platform": scope.platform,
                    "channel": scope.channel,
                    "eligible": scope.eligible,
                    "max_spend_usd": scope.max_spend_usd,
                }
                for scope in catalog_scopes(candidates)
            ],
            "candidates": [
                {
                    "ad_variant_id": candidate.ad.ad_id,
                    "scope_id": candidate.scope.scope_id,
                    "ad_source": candidate.ad.ad_source,
                    "campaign_id": candidate.ad.campaign_id,
                    "deliveries": [delivery.delivery_id for delivery in candidate.deliveries],
                    "cap_usd": candidate.cap,
                    "cap_sources": candidate.cap_sources,
                    "limit_id": candidate.limit_id,
                }
                for candidate in candidates
            ],
        },
        "cutoff": {
            "as_of": request.as_of.isoformat(),
            "decisions": [
                {
                    "ad_variant_id": candidate.ad.ad_id,
                    "scope_id": candidate.scope.scope_id,
                    "outcome_status": candidate.outcomes.status,
                    "outcome_source_ids": candidate.outcomes.source_ids,
                    "outcome_pending_ids": candidate.outcomes.pending_ids,
                    "outcome_excluded_after_cutoff": candidate.outcomes.excluded_ids,
                    "secondary_status": candidate.secondary.status,
                    "secondary_source_ids": candidate.secondary.source_ids,
                    "secondary_pending_ids": candidate.secondary.pending_ids,
                    "secondary_excluded_after_cutoff": candidate.secondary.excluded_ids,
                }
                for candidate in candidates
            ],
        },
        "metrics": [
            {
                "ad_variant_id": metric_row["ad_variant_id"],
                "scope_id": metric_row["scope"]["scope_id"],
                "inputs": {
                    "spend_usd": metric_row["spend_usd"],
                    "qualifying_outcomes": metric_row["qualifying_outcomes"],
                    "unit_value_usd": next(
                        (
                            candidate.unit_value
                            for candidate in candidates
                            if candidate.ad.ad_id == metric_row["ad_variant_id"]
                            and candidate.scope.scope_id == metric_row["scope"]["scope_id"]
                        ),
                        None,
                    ),
                    "incentive_cost_usd": request.incentive_cost_usd,
                },
                "primary": metric_row["primary"],
                "secondary": metric_row["secondary"],
            }
            for metric_row in decision_metrics
        ],
        "excluded_candidates": [
            {
                "ad_variant_id": candidate.ad.ad_id,
                "scope_id": candidate.scope.scope_id,
                "reasons": candidate.exclusion_reasons,
            }
            for candidate in candidates
            if candidate.exclusion_reasons
        ],
        "allocation": allocations,
        "unallocated_budget_usd": unallocated,
        "comparisons": analyzed + proposed,
        "creative_recommendations": creative_recs,
        "validation": validate(request, candidates, allocations, unallocated),
    }


def catalog_scopes(candidates: list[Candidate]) -> list[Scope]:
    seen: dict[str, Scope] = {}
    for candidate in candidates:
        seen.setdefault(candidate.scope.scope_id, candidate.scope)
    return [seen[scope_id] for scope_id in sorted(seen)]


def validate(
    request: Request,
    candidates: list[Candidate],
    allocations: list[dict],
    unallocated: float,
) -> dict:
    by_key = {candidate.key: candidate for candidate in candidates}
    findings: list[str] = []
    checks: list[dict] = []

    total = sum(float(item["allocation_usd"]) for item in allocations)
    within_budget = total <= float(request.budget_usd) + 1e-6
    checks.append(
        {
            "check": "budget",
            "passed": within_budget,
            "detail": f"allocated {total:g} of {request.budget_usd:g}",
        }
    )
    if not within_budget:
        findings.append("allocations exceed budget")

    unallocated_ok = abs((float(request.budget_usd) - total) - float(unallocated)) < 0.011
    checks.append(
        {
            "check": "unallocated",
            "passed": unallocated_ok,
            "detail": f"unallocated {unallocated:g} equals budget minus allocations",
        }
    )
    if not unallocated_ok:
        findings.append("unallocated budget does not reconcile")

    for allocation in allocations:
        key = (allocation["scope"]["scope_id"], allocation["ad_variant_id"])
        candidate = by_key.get(key)
        cap = candidate.cap if candidate else None
        cap_ok = cap is None or float(allocation["allocation_usd"]) <= float(cap) + 1e-6
        checks.append(
            {
                "check": f"cap:{key[1]}:{key[0]}",
                "passed": cap_ok,
                "detail": f"allocated {allocation['allocation_usd']:g} against cap {cap}",
            }
        )
        if not cap_ok:
            findings.append(f"cap exceeded for {key[1]} in {key[0]}")
        if candidate is None or not candidate.fundable:
            findings.append(f"funded candidate {key[1]} in {key[0]} is not fundable")

    return {"checks": checks, "findings": findings, "passed": not findings}
