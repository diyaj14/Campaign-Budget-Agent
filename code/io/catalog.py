from __future__ import annotations

from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import DefaultDict

from code.io.db import Database
from code.io.parse import to_bool, to_date, to_float, to_int, to_text
from code.models import (
    ABTestRecord,
    Ad,
    AdLimit,
    Delivery,
    OutcomeReport,
    Scope,
    SecondaryReport,
    VideoSegment,
)


class Catalog:
    """In-memory, read-only index of every dataset table."""

    def __init__(self, root: Path):
        self.root = Path(root)
        self.ads: dict[str, Ad] = {}
        self.scope_by_id: dict[str, Scope] = {}
        self.scopes_by_case: DefaultDict[str, list[Scope]] = defaultdict(list)
        self.deliveries_by_scope: DefaultDict[str, list[Delivery]] = defaultdict(list)
        self.outcomes_by_delivery: DefaultDict[str, list[OutcomeReport]] = defaultdict(list)
        self.secondary_by_delivery: DefaultDict[str, list[SecondaryReport]] = defaultdict(list)
        self.ab_tests_by_delivery: DefaultDict[str, list[ABTestRecord]] = defaultdict(list)
        self.limits_by_scope: DefaultDict[str, list[AdLimit]] = defaultdict(list)
        self.segments_by_delivery: DefaultDict[str, list[VideoSegment]] = defaultdict(list)

    @classmethod
    def load(cls, root: Path) -> "Catalog":
        catalog = cls(root)
        db = Database(root)
        catalog._load_ads(db)
        catalog._load_scopes(db)
        catalog._load_deliveries(db)
        catalog._load_outcomes(db)
        catalog._load_secondary(db)
        catalog._load_ab_tests(db)
        catalog._load_limits(db)
        catalog._load_segments(db)
        catalog._index_scope_deliveries()
        return catalog

    def _load_ads(self, db: Database) -> None:
        for row in db.table_rows("ads.sqlite", "ads"):
            ad = Ad(
                ad_id=to_text(row["ad_id"]),
                campaign_id=to_text(row["campaign_id"]),
                ad_copy=to_text(row.get("ad_copy")),
                cta=to_text(row.get("cta")),
                media_path=to_text(row.get("media_path")),
                ad_source=to_text(row.get("ad_source")),
                brand=to_text(row.get("brand")),
            )
            self.ads[ad.ad_id] = ad

    def _load_scopes(self, db: Database) -> None:
        for row in db.table_rows("case_scopes.sqlite", "case_scopes"):
            scope = Scope(
                scope_id=to_text(row["scope_id"]),
                case_id=to_text(row.get("case_id")),
                country=to_text(row.get("country")),
                region=to_text(row.get("region")),
                audience=to_text(row.get("audience")),
                platform=to_text(row.get("platform")),
                channel=to_text(row.get("channel")),
                device=to_text(row.get("device")),
                os=to_text(row.get("os")),
                language=to_text(row.get("language")),
                age_band=to_text(row.get("age_band")),
                eligible=to_bool(row.get("eligible")),
                max_spend_usd=to_float(row.get("max_spend_usd")),
            )
            self.scope_by_id[scope.scope_id] = scope
            if scope.case_id:
                self.scopes_by_case[scope.case_id].append(scope)

    def _load_deliveries(self, db: Database) -> None:
        for row in db.table_rows("delivery_report.sqlite", "delivery_report"):
            delivery = Delivery(
                delivery_id=to_text(row["delivery_id"]),
                scope_id=to_text(row["scope_id"]),
                delivery_date=to_date(row.get("delivery_date")),
                impressions=to_int(row.get("impressions")),
                clicks=to_int(row.get("clicks")),
                interactions=to_int(row.get("interactions")),
                video_starts=to_int(row.get("video_starts")),
                spend_usd=to_float(row.get("spend_usd")),
                ad_id=to_text(row["ad_id"]),
            )
            self.deliveries_by_scope[delivery.scope_id].append(delivery)

    def _load_outcomes(self, db: Database) -> None:
        for row in db.table_rows("outcome_reports.sqlite", "outcome_reports"):
            report = OutcomeReport(
                report_id=to_text(row["report_id"]),
                delivery_id=to_text(row["delivery_id"]),
                event=to_text(row.get("event")),
                stage=to_text(row.get("stage")),
                count=to_int(row.get("count")),
                reported_on=to_date(row.get("reported_on")),
                settles_on=to_date(row.get("settles_on")),
                measurement_definition=to_text(row.get("measurement_definition")),
            )
            self.outcomes_by_delivery[report.delivery_id].append(report)

    def _load_secondary(self, db: Database) -> None:
        for row in db.table_rows("secondary_reports.sqlite", "secondary_reports"):
            report = SecondaryReport(
                report_id=to_text(row["report_id"]),
                delivery_id=to_text(row["delivery_id"]),
                metric=to_text(row.get("metric")),
                numerator=to_int(row.get("numerator")),
                denominator=to_int(row.get("denominator")),
                window_days=to_int(row.get("window_days")),
                reported_on=to_date(row.get("reported_on")),
                settles_on=to_date(row.get("settles_on")),
            )
            self.secondary_by_delivery[report.delivery_id].append(report)

    def _load_ab_tests(self, db: Database) -> None:
        for row in db.table_rows("ab_tests.sqlite", "ab_tests"):
            record = ABTestRecord(
                comparison_id=to_text(row["comparison_id"]),
                arm_id=to_text(row["arm_id"]),
                delivery_id=to_text(row["delivery_id"]),
                assignment_method=to_text(row.get("assignment_method")),
                changed_element=to_text(row.get("changed_element")),
                held_fixed=to_text(row.get("held_fixed")),
                reported_on=to_date(row.get("reported_on")),
            )
            self.ab_tests_by_delivery[record.delivery_id].append(record)

    def _load_limits(self, db: Database) -> None:
        for row in db.table_rows("ad_limits.sqlite", "ad_limits"):
            limit = AdLimit(
                limit_id=to_text(row["limit_id"]),
                scope_id=to_text(row["scope_id"]),
                ad_id=to_text(row["ad_id"]),
                max_spend_usd=to_float(row.get("max_spend_usd")) or 0.0,
                remaining_capacity=to_int(row.get("remaining_capacity")),
                effective_on=to_date(row.get("effective_on")),
                reported_on=to_date(row.get("reported_on")),
                reason=to_text(row.get("reason")),
            )
            self.limits_by_scope[limit.scope_id].append(limit)

    def _load_segments(self, db: Database) -> None:
        for row in db.table_rows("video_segment_metrics.sqlite", "video_segment_metrics"):
            segment = VideoSegment(
                segment_report_id=to_text(row["segment_report_id"]),
                delivery_id=to_text(row["delivery_id"]),
                segment_start_ms=to_int(row.get("segment_start_ms")) or 0,
                segment_end_ms=to_int(row.get("segment_end_ms")) or 0,
                playbacks_at_start=to_int(row.get("playbacks_at_start")),
                playbacks_at_end=to_int(row.get("playbacks_at_end")),
                cta_clicks=to_int(row.get("cta_clicks")),
                reported_on=to_date(row.get("reported_on")),
            )
            self.segments_by_delivery[segment.delivery_id].append(segment)

    def _index_scope_deliveries(self) -> None:
        for deliveries in self.deliveries_by_scope.values():
            deliveries.sort(
                key=lambda d: (
                    d.delivery_date is None,
                    d.delivery_date or date.min,
                    d.delivery_id,
                )
            )

    def limits_for(self, scope_id: str) -> list[AdLimit]:
        return self.limits_by_scope.get(scope_id, [])
