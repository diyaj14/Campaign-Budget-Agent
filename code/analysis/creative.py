from __future__ import annotations

from datetime import date
from typing import Iterable, Optional

from code.io.catalog import Catalog
from code.models import Delivery

CREATIVE_KEYWORDS = (
    "opening",
    "video",
    "shot",
    "scene",
    "segment",
    "playback",
)
VIDEO_SUFFIXES = (".mp4", ".mov", ".m4v", ".webm")


def _timestamp(milliseconds: int) -> str:
    seconds = max(0, milliseconds // 1000)
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


def build_recommendation(
    funded: Iterable[dict],
    catalog: Catalog,
    as_of: date,
    question: str,
) -> list[dict]:
    lowered = question.lower()
    if not any(keyword in lowered for keyword in CREATIVE_KEYWORDS):
        return []

    for item in funded:
        ad = item["ad"]
        media_path = (ad.media_path or "").lower()
        if not media_path.endswith(VIDEO_SUFFIXES):
            continue
        segments = [
            segment
            for delivery in item["deliveries"]
            for segment in catalog.segments_by_delivery.get(delivery.delivery_id, [])
            if segment.reported_on is not None and segment.reported_on <= as_of
        ]
        if not segments:
            continue
        best = max(
            segments,
            key=lambda segment: (
                segment.cta_clicks or 0,
                segment.playbacks_at_start or 0,
            ),
        )
        if (best.cta_clicks or 0) <= 0:
            continue
        reference = f"{_timestamp(best.segment_start_ms)}\u2013{_timestamp(best.segment_end_ms)}"
        return [
            {
                "ad_variant_id": ad.ad_id,
                "element": "video opening",
                "reference": reference,
                "proposed_change": (
                    f"Open with the segment at {reference}, which drew the most CTA clicks "
                    f"({best.cta_clicks}) among the reviewed segments."
                ),
                "reason": (
                    "That segment has the strongest measured CTA interest; lead with it and "
                    "judge the edit on qualifying outcomes and the client's secondary limit."
                ),
                "source_id": best.segment_report_id,
            }
        ]
    return []
