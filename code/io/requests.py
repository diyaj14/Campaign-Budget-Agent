from __future__ import annotations

import csv
from pathlib import Path
from typing import Iterable, Optional

from code.io.parse import to_date, to_float, to_text
from code.models import Request


REQUEST_FILES = {
    "scored": "marketing_requests.csv",
    "sample": "sample_marketing_requests.csv",
}


def load_requests(
    root: Path,
    kind: str = "scored",
    case_ids: Optional[Iterable[str]] = None,
    limit: Optional[int] = None,
) -> list[Request]:
    filename = REQUEST_FILES[kind]
    path = Path(root) / "dataset" / filename
    wanted = set(case_ids) if case_ids else None
    requests: list[Request] = []
    with path.open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            case_id = (row.get("case_id") or "").strip()
            if not case_id:
                continue
            if wanted is not None and case_id not in wanted:
                continue
            requests.append(
                Request(
                    case_id=case_id,
                    campaign_id=to_text(row.get("campaign_id")) or "",
                    question=(row.get("question") or "").strip(),
                    as_of=to_date(row.get("as_of")),
                    decision_deadline=to_date(row.get("decision_deadline")),
                    budget_usd=to_float(row.get("budget_usd")) or 0.0,
                    objective=to_text(row.get("objective")) or "",
                    success_event=to_text(row.get("success_event")) or "",
                    outcome_value_usd=to_float(row.get("outcome_value_usd")),
                    incentive_cost_usd=to_float(row.get("incentive_cost_usd")),
                    secondary_metric=to_text(row.get("secondary_metric")) or "",
                    secondary_operator=to_text(row.get("secondary_operator")) or "<=",
                    secondary_limit_pct=to_float(row.get("secondary_limit_pct")) or 0.0,
                )
            )
            if limit is not None and 0 <= limit <= len(requests):
                break
    if limit is not None:
        requests = requests[:limit]
    return requests


def request_path(root: Path, kind: str) -> Path:
    return Path(root) / "dataset" / REQUEST_FILES[kind]
