from __future__ import annotations

import argparse
import json
import sys
import time
import uuid
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from code.generation.agent import (  # noqa: E402
    LLM_PROMPT_VERSION,
    CampaignPlanningAgent,
)
from code.generation.llm import LLMClient, UsageTracker  # noqa: E402
from code.generation.output import write_output  # noqa: E402
from code.generation.settings import Settings  # noqa: E402
from code.generation.vision import VISION_PROMPT_VERSION  # noqa: E402
from code.io.briefs import load_briefs  # noqa: E402
from code.io.catalog import Catalog  # noqa: E402
from code.io.requests import load_requests  # noqa: E402

PIPELINE_VERSION = "0.8.0"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate grounded campaign plans with VLM/LLM reasoning."
    )
    parser.add_argument(
        "--kind",
        choices=["scored", "sample"],
        default="scored",
        help="Which request file to run (default: scored).",
    )
    parser.add_argument(
        "--case",
        action="append",
        dest="cases",
        help="Case ID to include; repeatable. Default: every request in the file.",
    )
    parser.add_argument(
        "--limit", type=int, default=None, help="Only process the first N requests."
    )
    parser.add_argument(
        "--out", default="output.csv", help="Output CSV path (default: output.csv)."
    )
    parser.add_argument(
        "--trace-dir",
        default="code/traces/opencode",
        help="Trace directory (default: code/traces/opencode).",
    )
    parser.add_argument(
        "--manifest",
        default="code/run_manifest.json",
        help="Run manifest path (default: code/run_manifest.json).",
    )
    parser.add_argument(
        "--checkpoint",
        default=None,
        help="Case checkpoint JSONL; default: code/.cache/opencode/checkpoints/<kind>.jsonl.",
    )
    parser.add_argument(
        "--no-resume",
        action="store_true",
        help="Ignore an existing checkpoint and regenerate every selected case.",
    )
    parser.add_argument(
        "--rpm",
        type=int,
        default=None,
        help="Model requests per minute (default: OPENCODE_LLM_RPM or 8).",
    )
    parser.add_argument(
        "--quiet", action="store_true", help="Only print the final summary line."
    )
    return parser.parse_args(argv)


def _load_checkpoint(path: Path) -> dict[str, dict]:
    if not path.is_file():
        return {}
    entries: dict[str, dict] = {}
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            case_id = entry.get("case_id")
            if isinstance(case_id, str) and isinstance(entry.get("signature"), str):
                entries[case_id] = entry
    return entries


def _append_checkpoint(path: Path, entry: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False, separators=(",", ":")))
        handle.write("\n")


def _write_cases(path: Path, traces: list[dict]) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".jsonl.tmp")
    with temp.open("w", encoding="utf-8", newline="\n") as handle:
        for trace in traces:
            handle.write(json.dumps(trace, ensure_ascii=False, separators=(",", ":")))
            handle.write("\n")
    temp.replace(path)
    return len(traces)


def _write_manifest(path: Path, manifest: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    started = time.time()
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run_id = f"{timestamp}-{uuid.uuid4().hex[:8]}"

    settings = Settings.load(ROOT)
    try:
        settings.require_provider(settings.planner_provider)
        settings.require_provider(settings.vision_provider)
    except RuntimeError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 3
    if args.rpm is not None:
        settings = replace(settings, rpm=max(1, args.rpm))

    catalog = Catalog.load(ROOT)
    briefs = load_briefs(ROOT)
    requests = load_requests(
        ROOT, kind=args.kind, case_ids=args.cases, limit=args.limit
    )
    if not requests:
        print("No requests matched the requested selection.", file=sys.stderr)
        return 2

    out_path = ROOT / args.out
    trace_dir = ROOT / args.trace_dir
    trace_dir.mkdir(parents=True, exist_ok=True)
    trace_path = trace_dir / "cases.jsonl"

    checkpoint_path = (
        ROOT / args.checkpoint
        if args.checkpoint
        else settings.checkpoint_dir / f"{args.kind}.jsonl"
    )
    checkpoint = {} if args.no_resume else _load_checkpoint(checkpoint_path)

    usage = UsageTracker()
    client = LLMClient(settings, usage)
    agent = CampaignPlanningAgent(
        catalog=catalog,
        settings=settings,
        client=client,
        usage=usage,
        dataset_root=ROOT / "dataset",
    )

    rows: list[dict] = []
    traces: list[dict] = []
    validation_findings: list[dict] = []
    reused = 0
    vision_cache_hits = 0
    for index, request in enumerate(requests, start=1):
        signature = agent.signature(request)
        cached = checkpoint.get(request.case_id)
        if cached and cached.get("signature") == signature:
            row = cached["row"]
            trace = cached["trace"]
            usage.extend(cached.get("usage_events") or [])
            reused += 1
        else:
            result = agent.plan(request, briefs.get(request.campaign_id))
            row = result.row
            trace = result.trace
            _append_checkpoint(
                checkpoint_path,
                {
                    "case_id": request.case_id,
                    "signature": signature,
                    "row": row,
                    "trace": trace,
                    "usage_events": result.usage_events,
                },
            )
        vision_cache_hits += sum(
            1 for item in trace.get("media_inspection", []) if item.get("cached")
        )
        rows.append(row)
        traces.append(trace)
        findings = trace.get("validation_findings") or []
        if findings:
            validation_findings.append(
                {"case_id": request.case_id, "findings": findings}
            )
        if not args.quiet and (index % 25 == 0 or index == len(requests)):
            print(
                f"planned {index}/{len(requests)} cases "
                f"({reused} reused from checkpoint)",
                flush=True,
            )

    written = write_output(out_path, rows)
    traced = _write_cases(trace_path, traces)
    # Retire the legacy per-case format only after the replacement is durable.
    for stale in trace_dir.glob("case_*.json"):
        stale.unlink()
    case_ids = [row["case_id"] for row in rows]
    duplicates = sorted({case_id for case_id in case_ids if case_ids.count(case_id) > 1})
    elapsed = time.time() - started
    models = usage.models()
    totals = usage.totals()
    average = totals["total"] / len(requests) if requests else 0

    manifest = {
        "run_id": run_id,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "entrypoint": "python code/main.py",
        "input": {
            "kind": args.kind,
            "path": f"dataset/{args.kind}_marketing_requests.csv"
            if args.kind == "sample"
            else "dataset/marketing_requests.csv",
            "requested_cases": args.cases,
            "cases": len(requests),
        },
        "config": {
            "pipeline_version": PIPELINE_VERSION,
            "llm_prompt_version": LLM_PROMPT_VERSION,
            "vision_prompt_version": VISION_PROMPT_VERSION,
            "vision_provider": settings.vision_provider,
            "vision_model": settings.vision_model,
            "planner_provider": settings.planner_provider,
            "planner_model": settings.planner_model,
            "rpm": settings.rpm,
            "evidence_cutoff": "per-request as_of (inclusive)",
            "deterministic_verification": True,
            "allocation": "per-scope efficiency winners with scope-cap top-ups",
            "generation": "structured LLM, grounded in SQLite evidence and VLM media inspection",
        },
        "models": models,
        "tokens": {
            "input": totals["input"],
            "output": totals["output"],
            "total": totals["total"],
            "average_per_request": round(average, 2),
        },
        "cost": {
            "estimated": True,
            "total_usd": 0.0,
            "per_request_usd": 0.0,
            "note": "Provider usage is recorded; no billable charge is assumed for this run.",
        },
        "outputs": {
            "csv": args.out,
            "rows": written,
            "traces_file": f"{args.trace_dir}/cases.jsonl",
            "trace_count": traced,
            "reused_cases": reused,
            "vision_cache_hits": vision_cache_hits,
        },
        "validation": {
            "duplicate_case_ids": duplicates,
            "cases_with_findings": validation_findings,
            "elapsed_seconds": round(elapsed, 3),
            "passed": not duplicates and not validation_findings and traced == len(requests),
        },
    }
    _write_manifest(ROOT / args.manifest, manifest)

    print(
        f"run {run_id}: {written} rows, {traced} traces, {reused} reused, "
        f"{len(validation_findings)} cases with findings, {elapsed:.2f}s -> {args.out}"
    )
    return 0 if manifest["validation"]["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
