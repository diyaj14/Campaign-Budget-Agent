from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Optional


@dataclass(frozen=True)
class Brief:
    campaign_id: str
    brand: str
    title: str
    about: str
    total_budget_usd: Optional[float]
    testing_allowance_usd: Optional[float]
    decision_deadline_note: str
    source_path: str


@dataclass(frozen=True)
class Request:
    case_id: str
    campaign_id: str
    question: str
    as_of: date
    decision_deadline: Optional[date]
    budget_usd: float
    objective: str
    success_event: str
    outcome_value_usd: Optional[float]
    incentive_cost_usd: Optional[float]
    secondary_metric: str
    secondary_operator: str
    secondary_limit_pct: float


@dataclass(frozen=True)
class Scope:
    scope_id: str
    case_id: Optional[str]
    country: Optional[str]
    region: Optional[str]
    audience: Optional[str]
    platform: Optional[str]
    channel: Optional[str]
    device: Optional[str]
    os: Optional[str]
    language: Optional[str]
    age_band: Optional[str]
    eligible: Optional[bool]
    max_spend_usd: Optional[float]


@dataclass(frozen=True)
class Ad:
    ad_id: str
    campaign_id: str
    ad_copy: Optional[str]
    cta: Optional[str]
    media_path: Optional[str]
    ad_source: Optional[str]
    brand: Optional[str]


@dataclass(frozen=True)
class Delivery:
    delivery_id: str
    scope_id: str
    delivery_date: Optional[date]
    impressions: Optional[int]
    clicks: Optional[int]
    interactions: Optional[int]
    video_starts: Optional[int]
    spend_usd: Optional[float]
    ad_id: str


@dataclass(frozen=True)
class OutcomeReport:
    report_id: str
    delivery_id: str
    event: str
    stage: Optional[str]
    count: Optional[int]
    reported_on: Optional[date]
    settles_on: Optional[date]
    measurement_definition: Optional[str]


@dataclass(frozen=True)
class SecondaryReport:
    report_id: str
    delivery_id: str
    metric: str
    numerator: Optional[int]
    denominator: Optional[int]
    window_days: Optional[int]
    reported_on: Optional[date]
    settles_on: Optional[date]


@dataclass(frozen=True)
class AdLimit:
    limit_id: str
    scope_id: str
    ad_id: str
    max_spend_usd: float
    remaining_capacity: Optional[int]
    effective_on: Optional[date]
    reported_on: Optional[date]
    reason: Optional[str]


@dataclass(frozen=True)
class ABTestRecord:
    comparison_id: str
    arm_id: str
    delivery_id: str
    assignment_method: Optional[str]
    changed_element: Optional[str]
    held_fixed: Optional[str]
    reported_on: Optional[date]


@dataclass(frozen=True)
class VideoSegment:
    segment_report_id: str
    delivery_id: str
    segment_start_ms: int
    segment_end_ms: int
    playbacks_at_start: Optional[int]
    playbacks_at_end: Optional[int]
    cta_clicks: Optional[int]
    reported_on: Optional[date]
