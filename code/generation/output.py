from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Iterable

COLUMNS = [
    "case_id",
    "allocations_json",
    "unallocated_budget_usd",
    "decision_metrics_json",
    "creative_recommendations_json",
    "comparisons_json",
    "evidence_refs_json",
    "rationale",
]

JSON_COLUMNS = COLUMNS[1:-1]


def json_cell(value) -> str:
    payload = value if value is not None else []
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def write_output(path: Path, rows: Iterable[dict]) -> int:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            record = {column: row.get(column) for column in COLUMNS}
            for column in JSON_COLUMNS:
                record[column] = json_cell(row.get(column))
            if record["rationale"] is None:
                record["rationale"] = ""
            writer.writerow(record)
            count += 1
    return count


def read_rows(path: Path) -> list[dict]:
    with Path(path).open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))
