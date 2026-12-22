# Technical Blueprint — Are the Campaigns Working?

## 1. Proposed implementation

Use a Python pipeline with deterministic data access, metric calculation, constraint checking, and CSV serialization. Put any language-model use behind a narrow interface that receives a compact, source-cited evidence packet and returns structured recommendation text. The model should not calculate authoritative rates or override eligibility, budgets, or guardrails.

```text
requests.csv + campaign briefs + read-only SQLite files + media
                         |
                 Case / brief loader
                         |
          Evidence repository (case/scope/as_of)
                         |
         Normalize facts + source references
             /                         \
      Metric engine                 Creative inspector
             \                         /
           Comparison analysis + evidence packet
                         |
             Objective-aware allocator
                         |
         Plan writer (structured JSON objects)
                         |
           Deterministic validator/evaluator
                         |
                  output.csv + traces
```

Keep the evaluator as a separate module/process from plan generation so it can independently recalculate constraints and evidence checks.

## 2. Module boundaries

Suggested structure under `code/`:

```text
code/
  main.py                    # CLI/run orchestration
  config.py                  # paths, run options, provider selection
  models.py                  # typed request, evidence, metric, plan objects
  io/
    requests.py              # CSV input/output and exact row preservation
    briefs.py                # campaign brief parsing
    sqlite_repo.py           # read-only DB connections and scoped queries
    media.py                 # asset resolution and safe metadata extraction
  analysis/
    evidence.py              # as_of filtering, status and source normalization
    metrics.py               # primary/secondary formulas and uncertainty/status
    comparisons.py           # test arm joins, pooled calculations, comparability
    creatives.py             # targeted copy/image/video review and citations
    allocator.py             # eligibility, caps, ranking, budget split
    experiment.py            # proposed design, cost and timing feasibility
  generation/
    planner.py               # evidence-packet to plan, optional model adapter
    prompts/                  # versioned structured-output prompt templates
  validation/
    output.py                # schema and arithmetic checks
    evaluator.py             # independent per-case evidence/reasoning/decision verdict
  evaluation/
    evaluation.md
    usage_report.md
  tests/                      # add focused tests when implementation/testing is requested
```

The existing starter files are zero bytes. Treat this as a proposed layout, not a claim that modules already exist.

## 3. Data access and normalized records

### Ingestion

1. Read requests as strings first, parse dates/decimals explicitly, validate required fields and uniqueness of `case_id`.
2. Parse the campaign brief selected by `campaign_id` and retain source path plus relevant brief section IDs/labels.
3. Open SQLite databases read-only. The table/column inventory below has now been independently introspected. At startup, assert the expected tables and required columns; fail with a clear schema error if they drift.
4. Resolve each case's scopes from `case_id`; fetch deliveries by those `scope_id`s; join catalog by `ad_id`; join reports/tests through delivery IDs. Restrict queries by case, campaign, and scope before loading media.
5. Keep peer rows segregated from client rows. Only include them in normalized evidence when a documented comparability rule passes.

### SQLite inventory observed from the immutable kickoff data

| File/table | Keys and evaluator-relevant columns |
|---|---|
| `case_scopes.sqlite` / `case_scopes` | `scope_id` primary key; `case_id`; country/region/audience/platform/channel/device/OS/language/age; `eligible`; `max_spend_usd` |
| `ad_limits.sqlite` / `ad_limits` | `limit_id` primary key; `scope_id`, `ad_id`; `max_spend_usd`, `remaining_capacity`; `effective_on`, `reported_on`, `reason` |
| `ads.sqlite` / `ads` | `ad_id` primary key; `campaign_id`, `ad_copy`, `cta`, `media_path`, `ad_source`, `brand` |
| `delivery_report.sqlite` / `delivery_report` | `delivery_id` primary key; `scope_id`, `ad_id`, `delivery_date`; impressions, clicks, interactions, video starts, `spend_usd` |
| `outcome_reports.sqlite` / `outcome_reports` | `report_id` primary key; `delivery_id`, `event`, `stage`, `count`, `reported_on`, `settles_on`, `measurement_definition` |
| `secondary_reports.sqlite` / `secondary_reports` | `report_id` primary key; `delivery_id`, `metric`, numerator/denominator, `window_days`, `reported_on`, `settles_on` |
| `ab_tests.sqlite` / `ab_tests` | Composite primary key `(comparison_id, arm_id, delivery_id)`; assignment method, changed element, held fixed, `reported_on` |
| `video_segment_metrics.sqlite` / `video_segment_metrics` | `segment_report_id` primary key; `delivery_id`, segment boundaries in ms, start/end playbacks, CTA clicks, `reported_on` |

The intended join chain is request `case_id` → case scopes `scope_id` → deliveries `delivery_id`; delivery `ad_id` → catalog; delivery IDs → outcome/secondary/video reports and A/B test arms. `ad_limits` are joined by `(scope_id, ad_id)`. Validate report snapshot and settlement semantics before treating these structural joins as metric definitions.

### Internal evidence object

Normalize each source fact into a record containing at least:

```text
source_id, source_type, case_id, campaign_id, scope_id, ad_id, delivery_id,
value(s), unit, numerator, denominator, event_date, published_at,
window_start, window_end, status, raw_definition, eligible, provenance
```

Preserve raw report definitions and keys alongside normalized values. Do not collapse two rows merely because they share an ad or scope; reporting windows and delivery assignments matter.

### Temporal policy

- Apply `as_of` to evidence availability, not just event date: a report published after cutoff is unavailable for today's choice even if the delivery predates it.
- Track both delivery period and report publication date. A fully observed outcome may be `confirmed`; ongoing/expected reporting is `pending`; a truncated measurement window is `partial_window`.
- A zero denominator yields an unavailable rate (`value: null`), not zero percent. Missing report and confirmed zero count are distinct states.
- Apply the same policy to completed tests and secondary review windows. A future proposed test may use the request's decision deadline but cannot change the current evidence packet.

## 4. Analysis and decision flow

For each request:

1. **Build case context.** Combine request, campaign brief, allowed scopes, eligibility, limits, and decision/deadline dates.
2. **Retrieve evidence.** Load relevant client deliveries and available reports for the requested success event and secondary metric. Include supporting funnel steps only when they explain the qualifying outcome.
3. **Compute metrics.** Use a registry for each `success_event`, `objective`, and `secondary_metric`. For `cost_per_outcome`, compute supported spend divided by qualifying outcomes at the appropriate scope/window. For `max_confirmed_outcomes`, rank confirmed qualifying counts, preserving spend and caps. For `net_value`, use the request's signed value and incentive-cost terms exactly as stated and make the calculation auditable. Add specialized metric formulas only after validating report definitions.
4. **Analyze comparisons.** Map test arms to delivery IDs; aggregate only compatible deliveries, show primary and secondary results per arm, and identify pending data. Check whether the test isolates the claimed variable. When not isolated, describe it as a full-ad/arm comparison.
5. **Inspect creative selectively.** Start from ads tied to candidate deliveries. Review copy/CTA metadata first; inspect referenced image/video only where it could alter placement or a proposed edit. For video, use segment metrics to find a promising timestamp, then verify the actual linked video segment before making a creative claim.
6. **Filter candidates.** Remove ineligible scopes, ended/invalid placements, candidates with confirmed secondary breaches, and candidates that violate ad/scope caps. Unknown secondary evidence should be marked unknown and handled conservatively, not represented as a pass.
7. **Allocate.** Rank feasible candidates for the request objective, then distribute available budget subject to the request budget and all per-scope/ad limits. Use only a supportable spend amount; leave the rest unallocated. Do not turn historical average spend into an unsupported forecast. If there is no defensible funded candidate, return an empty allocation list and the full remainder.
8. **Consider a test.** When uncertainty could change the decision, define the arms, one controlled variable, fixed audience/placement/offer/copy as appropriate, primary and guardrail decision rule, and feasibility. Estimate both arms and fees from request-provided prices; check the resulting test budget against post-rollout funds. Check result timing against the specified decision date only when the request asks for that deadline.
9. **Write and validate.** Build typed plan objects from facts, add concise rationale, serialize compact JSON arrays, then recalculate all constraints before writing.

## 5. Allocation strategy

Keep ranking objective-aware and explicit rather than hiding it in a prompt:

- **Cost per outcome:** prioritize the lowest supportable cost per qualifying outcome among candidates that meet the secondary limit; compare like-for-like scopes and windows. Penalize or defer candidates whose counts are too sparse or pending to justify a booking.
- **Max confirmed outcomes:** prioritize eligible capacity with confirmed qualifying outcomes while respecting secondary rates and spend caps; do not equate impressions/clicks with the qualifying outcome.
- **Net value:** estimate value only from the signed contribution terms and qualifying units specified by the request; account for incentive cost only according to its stated definition and avoid double-subtracting terms already net of returns/credits.

Use a deterministic tie-breaker (for example: better guardrail margin, then more mature evidence, then stable `scope_id`/`ad_id` order). Keep this policy in configuration and record it in traces. If a spend response curve or minimum buy block is not supplied, do not invent one; allocations should not imply precision beyond the evidence.

## 6. Output and provenance contract

Write `output.csv` in the required column order:

```text
case_id,allocations_json,unallocated_budget_usd,decision_metrics_json,
creative_recommendations_json,comparisons_json,evidence_refs_json,rationale
```

Use Python's CSV writer and JSON encoder, UTF-8, LF line endings, compact single-line JSON. Follow `dataset/output_json.md` for object keys. Include `source_id` references for the facts behind the recommendation. Every nonempty allocation should have corresponding decision metrics and sufficient evidence refs. Preserve metric status and secondary `operator`, `limit`, and nullable `meets_limit`. The output budget remainder is computed from rollout allocations alone; test feasibility belongs in the comparison object.

## 7. Evaluator and observability

The evaluator should produce one verdict per `case_id` and identify the failed requirement, not just a scalar score. Recommended check groups:

- **Coverage/schema:** exact header, 500 unique cases, valid JSON arrays/objects, correct field types.
- **Evidence:** correct campaign/scope/ad/delivery joins, allowed evidence cutoff, valid source IDs, no peer/client mixing.
- **Metric integrity:** reproduce spend/outcome and rate calculations from report numerators/denominators, statuses, windows, units, and request-specific formulas.
- **Comparison integrity:** correct arm assignment, compatible pooling, both metrics considered, causal language matches design.
- **Decision integrity:** objective alignment, secondary guardrail, eligibility, scope/ad caps, total budget, remainder, and conservative handling of unknown evidence.
- **Creative/test integrity:** cited asset detail or timestamp; controlled proposed design; cost and timing checks when required.

Write machine-readable per-case traces during generation (request, retrieved source IDs, calculations, excluded candidates with reasons, allocation, validator findings, model calls/tokens). Use those traces to generate `code/evaluation/evaluation.md` and the run-matched `usage_report.md`. Keep prompts/version/config metadata but exclude keys and unrelated environment data.

## 8. Delivery sequence

1. **Data dictionary and semantic confirmation:** physical SQLite table/column discovery is complete. OpenCode confirms report snapshot semantics, brief-to-campaign mapping, metric definitions, and media references; publish the data dictionary and metric registry.
2. **Vertical slice:** implement one sample case end-to-end with deterministic joins, metrics, allocation, JSON output, and independent checks.
3. **Sample calibration:** process all 37 sample requests; compare structure and reasoning with `sample_output.csv`; investigate differences without copying sample rows into scored output.
4. **Constraint/edge-case coverage:** add cases for pending and partial windows, zero denominators, ended/zero-cap scopes, ad limits, net-value terms, completed tests, peer comparability, and media timestamps.
5. **Full run:** generate all 500 cases with stable ordering, trace each case, capture model usage if any, and produce evaluator verdicts.
6. **Review and package:** resolve evaluator failures, inspect CSV/archive contents, verify reproduction instructions, keep kickoff data untouched, and prepare the required `code.zip`, `output.csv`, and `chat_transcript.zip`.

The initial blueprint was written before implementation. SQLite tables and columns have since been introspected from the read-only kickoff files. The report-definition semantics and exact Orchestrate runtime/API contract remain to be confirmed before the full run.
