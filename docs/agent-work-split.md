# Agent Work Split and Integration Plan

## Goal

Let OpenCode and ChatGPT work in parallel without editing the same files or overwriting each other's changes. Enforce this with separate Git worktrees, explicit file ownership, a small frozen interface, and one integrator.

## Current status

- **ChatGPT:** independent evaluator framework is implemented on `chatgpt/evaluator`; reports have not been generated because the OpenCode output, run manifest, and `cases.jsonl` are not ready.
- **OpenCode:** owns the next step: inventory/confirm metric semantics, implement the agent pipeline, and provide one sample output row plus its trace and run metadata.

## Current isolation

- **OpenCode:** keep using the existing challenge checkout on branch `main`.
- **ChatGPT:** use the dedicated worktree on branch `chatgpt/evaluator` at the sibling path `..\hackerrank-orchestrate-chatgpt`.
- The ChatGPT worktree was created from the current committed `HEAD`; existing untracked planning documents and transcript files in `main` remain in the OpenCode checkout. Treat those files as read-only input from the ChatGPT worktree.
- Never point both applications at the same worktree while both are editing. Do not copy whole directories between worktrees.

## Ownership matrix

| Owner | Writable paths | Deliverable |
|---|---|---|
| OpenCode | `code/main.py`; `code/models.py`; all `code/io/**`, `code/analysis/**`, `code/generation/**`; `code/prompts/**`; `code/traces/opencode/**`; root `output.csv`; `docs/data-dictionary.md`; `code/run_manifest.json` | Data discovery, campaign evidence pipeline, metric calculations, creative review, comparison analysis, allocation, output generation, per-case evidence traces, and run telemetry |
| ChatGPT | `code/evaluation/**` in the `chatgpt/evaluator` worktree; `docs/requirements-analysis.md`; `docs/technical-blueprint.md`; this file; `agent-trace/chatgpt/**`; root `log.txt` in the OpenCode checkout as the sole log writer | Independent evaluator, evaluation report, usage report from OpenCode telemetry, requirements/architecture docs, and ChatGPT trace/log entries |
| Shared read-only | All `dataset/**`, challenge statement, and the other agent's owned paths | Source inputs and review material; never edit these during implementation |
| Release integrator (ChatGPT after handoff) | `code.zip`, `agent-trace.zip`, `chat_transcript.zip`; no source ownership transfer | Assemble fresh archives only after both workstreams are complete and reviewed |

`code/evaluation/**` is explicitly excluded from OpenCode's ownership. OpenCode must not rename, move, or reformat evaluator files. ChatGPT must not edit OpenCode's runtime, analysis, generation, traces, run manifest, or generated `output.csv`.

## Frozen handoff contract

Before implementation starts, OpenCode and ChatGPT use this interface. If a field needs to change, request it in the handoff message; the owner updates its file and announces the new version before either side implements against it.

1. OpenCode's runnable entry point is `python code/main.py` from the challenge root. Optional flags may be added, but the no-argument documented command must generate `output.csv` from the scored input.
2. `output.csv` follows the exact eight-column order and JSON rules in `problem_statement.md` and `dataset/output_json.md`.
3. OpenCode writes `code/traces/opencode/cases.jsonl`, exactly one JSON object per case. Schema v1 requires `schema_version: "1"`, `case_id`, `as_of`, `source_ids` (IDs actually used), `metric_calculations`, `excluded_candidates`, `allocations`, and `validation_findings`. `allocations` uses the same array/object shape as `allocations_json`, including nested `scope.scope_id` and `allocation_usd`. The evaluator checks case coverage, source IDs/cutoffs, output-reference retrieval, and trace/output allocation agreement; it consumes traces read-only and must not infer hidden evidence from prose alone.
4. `code/run_manifest.json` records run/input identity, entrypoint/config version, and a `models` array. Each model item contains `provider`, `model`, `calls`, `input_tokens`, `output_tokens`, and `estimated_cost_usd`; record `null` for telemetry that the provider does not expose. Additive fields are allowed. `usage_report.md` derives from the exact manifest for the run that generated `output.csv`.
5. The evaluator reads `output.csv`, the immutable dataset, `code/traces/opencode/`, and `code/run_manifest.json`; it writes only within `code/evaluation/`.
6. No evidence after the request's `as_of` can support today's allocation. The evaluator independently checks the cutoff, metric arithmetic/statuses, eligibility/caps, budget, comparison claims, source references, and CSV coverage.

## Work packages and order

### OpenCode — implementation and data work

1. Inventory SQLite tables/columns and brief formats; publish `docs/data-dictionary.md` with primary/join keys, report definitions, dates, and metric numerator/denominator fields.
2. Implement scoped, read-only data access and a normalized evidence model. Keep source IDs and report windows intact.
3. Implement metric registry and cutoff/status semantics; then completed-test aggregation and eligible/capped objective-aware allocation.
4. Add targeted creative inspection, keeping measured results separate from model-generated interpretation.
5. Generate per-case traces, the CSV, and run manifest. Use the 37 sample requests to calibrate before the full 500-case run.

### ChatGPT — evaluator and requirements work

1. Implement independent checks in `code/evaluation/` against the frozen trace/output contract; avoid importing planner internals so evaluator defects do not mirror planner defects.
2. Emit one reasoned verdict per `case_id`, grouped by schema/coverage, evidence, metrics, comparisons, creative/test support, and decision constraints.
3. After OpenCode produces a run, read its output and telemetry without editing them; report evaluator failures as a concise handoff list with `case_id`, failed rule, evidence, and expected correction.
4. Generate `evaluation.md` and `usage_report.md` only from the final output-generating run. If telemetry is absent, report it as unavailable rather than estimate it.

### Integration and release

1. OpenCode commits its work on `main` in small, scoped commits. ChatGPT commits evaluator changes on `chatgpt/evaluator`.
2. ChatGPT sends a merge-ready summary and commit ID. Integrate the evaluator branch into `main` only after the interfaces match; resolve any conflict by the file owner, not by taking an entire side's directory.
3. Run the agreed validation after integration, inspect the diff and generated artifacts, then prepare fresh archives. The person doing the final packaging does not edit source during packaging.

## Communication and change control

- Each handoff names: branch/worktree, files changed, commands run, outputs produced, known issues, and the next owner/action.
- One agent never edits another owner's files, even to make a quick fix. Send a precise change request to the owner.
- Keep the input dataset immutable. Regenerate outputs from source; never hand-edit `output.csv`.
- `log.txt` is a single-writer append-only file owned by ChatGPT. OpenCode sends a short session summary at each handoff; ChatGPT appends it serially. OpenCode must not edit or truncate it.
- Each agent writes only its own trace folder. Create/refresh combined archives only at final integration.
- If a branch is stale, fetch/rebase/merge explicitly and review the diff. Never use `reset --hard`, checkout-overwrite, or whole-directory copy as a conflict-resolution shortcut.

## First next actions

1. OpenCode verifies it remains in the existing `main` checkout and confirms report snapshot semantics, brief-to-campaign mapping, and the metric registry.
2. OpenCode shares one sample-case trace, output row, and matching run manifest before scaling to all requests.
3. ChatGPT runs the evaluator from `chatgpt/evaluator` against OpenCode's sibling checkout and returns a case-specific findings handoff; fix each issue in the owning workstream.

No implementation or tests were run as part of defining this work split.
