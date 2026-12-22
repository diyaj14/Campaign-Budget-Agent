# Data Dictionary

Challenge: **Are the Campaigns Working?** (HackerRank Orchestrate, December 2026)
Scope: read-only inventory of `dataset/` as provided. Written for OpenCode's implementation of the evidence pipeline, planner, and trace contract. Dataset files are immutable.

## Conventions

- **Dates** are ISO `YYYY-MM-DD` text. `as_of` is an inclusive cutoff: a record is visible only when `reported_on <= as_of`.
- **Money** is USD. Rates are percentages on a 0–100 scale (not fractions): `numerator / denominator * 100`.
- **Missing** values are SQL `NULL` or empty strings. Never treat missing as zero. A measured zero is `0`.
- **JSON output rules**: every `_json` cell is a JSON array of objects; use `[]` when empty and `null` for an unreportable value. Compact, single-line JSON in the CSV.
- All SQLite files are separate databases. There are **no SQL cross-file joins**; join on IDs in application code.
- The provided `dataset/` directory is input only. Generators must write `output.csv` at the repository root.

## File inventory

| File | Grain | Rows | Purpose |
|---|---|---|---|
| `marketing_requests.csv` | one scored request | 500 | Questions to answer; one `output.csv` row each |
| `sample_marketing_requests.csv` | one sample request | 37 | Development cases with worked plans |
| `sample_output.csv` | one worked plan | 37 | Reference answers in the exact output contract |
| `output.csv` | header only | 0 | Blank submission template (header is authoritative) |
| `campaign_briefs/*.md` | one campaign | 30 | Goal, audience, primary metric, budget, testing allowance |
| `case_scopes.sqlite` | one scope | 1,239 | Eligible markets/audiences/placements and spend caps |
| `ads.sqlite` | one ad variant | 221 | Copy, CTA, media path, source (campaign vs peer) |
| `delivery_report.sqlite` | one delivery | 2,155 | Impressions, clicks, interactions, video starts, spend |
| `outcome_reports.sqlite` | delivery × event | 4,571 | Funnel/outcome counts and publication/settlement dates |
| `secondary_reports.sqlite` | delivery × metric | 2,193 | Guardrail numerator/denominator and review window |
| `ab_tests.sqlite` | comparison × arm delivery | 210 | Completed comparison designs and arm assignments |
| `ad_limits.sqlite` | scope × ad revision | 792 | Ad-specific spend ceilings / stock blocks |
| `video_segment_metrics.sqlite` | delivery × segment | 594 | Playback and CTA engagement by timestamp range |
| `media/` | creative files | — | Images/videos referenced by `ads.media_path` |

## Requests (`marketing_requests.csv`, `sample_marketing_requests.csv`)

| Column | Type | Meaning |
|---|---|---|
| `case_id` | text | Primary key of the request |
| `campaign_id` | text | Foreign key to a campaign brief |
| `question` | text | Client ask; may contain values/terms not in SQL (see Quirks) |
| `as_of` | date | Evidence cutoff; nothing published later may support today's allocation |
| `decision_deadline` | date | When the client needs the decision |
| `budget_usd` | decimal | Total budget to allocate |
| `objective` | enum | `cost_per_outcome`, `net_value`, `max_confirmed_outcomes` |
| `success_event` | text | `outcome_reports.event` that counts as a qualifying outcome |
| `outcome_value_usd` | decimal/null | Contribution per qualifying outcome for `net_value` |
| `incentive_cost_usd` | decimal/null | Per-outcome incentive to subtract for `net_value` |
| `secondary_metric` | text | `secondary_reports.metric` to protect |
| `secondary_operator` | enum | `<=`, `>=` (data also uses `<`, `>`) |
| `secondary_limit_pct` | decimal | Limit on the 0–100 percent scale |

Observed distributions (scored): objectives `cost_per_outcome` 418, `net_value` 52, `max_confirmed_outcomes` 30; operators `<=` 490, `>=` 10; 30 campaigns, 30 success events; 36 requests carry `outcome_value_usd`; 10 carry `incentive_cost_usd`.

## Campaign briefs (`campaign_briefs/*.md`)

Markdown with stable labels:

- `Campaign ID` → `campaign_XX` (join key to `ads.campaign_id` and requests)
- `Primary metric` and `Qualifying outcome` (prose definition of attribution windows)
- `Total budget` and `Testing allowance` (campaign-level context; the request's `budget_usd` governs the plan)
- `Decision deadline` note

The brief supplies context and disambiguation (e.g., excluded orders). **The request row and trace evidence are authoritative for the scored decision.**

## `case_scopes.sqlite` → `case_scopes`

| Column | Meaning |
|---|---|
| `scope_id` | Primary key; referenced by deliveries, limits, output allocations |
| `case_id` | Owning request. **`NULL` = peer/reference scope not tied to a request** |
| `country`, `region`, `audience`, `platform`, `channel`, `device`, `os`, `language`, `age_band` | Delivery targeting dimensions |
| `eligible` | `1` usable, `0` ineligible, `NULL` unknown (all `NULL` rows are the 45 peer scopes) |
| `max_spend_usd` | Booking cap for this scope in the plan; `NULL` = no scope cap |

726 of 1,239 scopes are eligible; 80 eligible scopes have a `NULL` cap; 29 eligible scopes have a cap of `0`. `language` is frequently `NULL` and is not a reliable eligibility test on its own. A scope with `eligible = 0` must not receive spend even if performance looks strong. `case_id` links 1,194 scopes; peer-only scopes (`case_id NULL`) are benchmark material only.

## `ads.sqlite` → `ads`

| Column | Meaning |
|---|---|
| `ad_id` | Primary key (output calls it `ad_variant_id`) |
| `campaign_id` | Owning campaign (filter to the request's campaign before funding) |
| `ad_copy`, `cta` | Exact creative text and call to action |
| `media_path` | Path relative to `dataset/` (image/video); empty = text-only ad |
| `ad_source` | `campaign` (207) = fundable client ad; `peer` (14) = competitor benchmark, never fund |
| `brand` | Display brand |

Peer ads exist for comparative context only. Some campaigns contain ads from sibling brands (e.g., `campaign_25` = Anker soundcore + JBL); use `campaign_id` as the ownership test, not the brand name alone.

## `delivery_report.sqlite` → `delivery_report`

| Column | Meaning |
|---|---|
| `delivery_id` | Primary key; referenced by outcomes, secondary reports, A/B arms, video segments |
| `scope_id` | Scope where the ad ran |
| `delivery_date` | Date of delivery |
| `impressions`, `clicks`, `interactions`, `video_starts` | Observed engagement; `video_starts` is `NULL` for non-video |
| `spend_usd` | Observed historical spend |
| `ad_id` | Ad variant delivered |

Historical spend is *actual* past spend, **not** the amount to allocate. Allocation caps come from `case_scopes.max_spend_usd` and `ad_limits`. A scope may have several deliveries/ads; aggregate before comparing. Delivery dates span 2025-02-18 → 2026-12-09.

## `outcome_reports.sqlite` → `outcome_reports`

| Column | Meaning |
|---|---|
| `report_id` | Primary key (evidence source ID) |
| `delivery_id` | Delivery measured |
| `event` | Event label; campaign-specific (e.g., `first_fulfilled_attributed_app_order`) |
| `stage` | `funnel` (intermediate) or `outcome` (qualifying) |
| `count` | Observed count; `NULL` may mean not yet reported |
| `reported_on` | Publication date (visibility gate) |
| `settles_on` | Expected finalization date; usually `NULL` |
| `measurement_definition` | Optional prose; sparse |

Count only rows whose `event` equals the request's `success_event` and whose `stage = 'outcome'` for the primary metric. Funnel events are context, not qualifying outcomes. Publication dates range 2025-02-19 → 2026-12-22.

## `secondary_reports.sqlite` → `secondary_reports`

| Column | Meaning |
|---|---|
| `report_id` | Primary key (evidence source ID) |
| `delivery_id` | Delivery measured |
| `metric` | Guardrail metric name; must equal the request's `secondary_metric` |
| `numerator` | Count of bad/limit events; `NULL` = placeholder awaiting settlement |
| `denominator` | Reviewed base (e.g., installs) |
| `window_days` | Review window (2–8 days observed) |
| `reported_on` | Publication date (visibility gate) |
| `settles_on` | Finalization date when later than `reported_on` |

Rate formula: `numerator / denominator * 100`. A visible row with `numerator NULL` and `settles_on > as_of` is **pending** — it cannot be treated as zero or as a pass. Rows published after `as_of` are invisible even if they would settle the question. Enrollment: 2,193 rows across many metric families; the request's named metric is the only one that gates the decision.

## `ab_tests.sqlite` → `ab_tests`

| Column | Meaning |
|---|---|
| `comparison_id` | Test design ID shared by all arms |
| `arm_id` | Arm within the design |
| `delivery_id` | Delivery assigned to that arm |
| `assignment_method` | How the arm was drawn (prose, includes market/date) |
| `changed_element` | What differs in the treatment (prose) |
| `held_fixed` | What stayed constant (prose: copy, CTA, offer, audience, placement, dates, spend) |
| `reported_on` | Publication date of the comparison |

One comparison can include multiple arms/deliveries; pool deliveries per arm for spend, outcomes, and secondary rates. An A/B claim may isolate an element only if the design says the other factors were held fixed. `reported_on > as_of` → the comparison is not usable yet. 210 rows represent completed designs only.

## `ad_limits.sqlite` → `ad_limits`

| Column | Meaning |
|---|---|
| `limit_id` | Primary key (evidence source ID) |
| `scope_id`, `ad_id` | The placement/variant controlled |
| `max_spend_usd` | Spend ceiling for this pair |
| `remaining_capacity` | Mostly `NULL`; `0` = blocked/no capacity |
| `effective_on`, `reported_on` | When the limit applies and when it was published |
| `reason` | Operations/stock rationale |

There are **multiple revisions** for 194 scope/ad pairs. Use the latest revision with `reported_on <= as_of` **and** `effective_on <= as_of`; later revisions are not yet knowable or not yet in force. Effective/report dates span 2026-01-08 → 2026-12-21. `max_spend_usd = 0` or `remaining_capacity = 0` blocks the pair.

## `video_segment_metrics.sqlite` → `video_segment_metrics`

| Column | Meaning |
|---|---|
| `segment_report_id` | Primary key (evidence source ID) |
| `delivery_id` | Delivery/video measured |
| `segment_start_ms`, `segment_end_ms` | Bounds measured from the start of the linked original video |
| `playbacks_at_start`, `playbacks_at_end` | Viewers entering/leaving the segment |
| `cta_clicks` | CTA clicks attributed in the segment |
| `reported_on` | Publication date (visibility gate) |

Use timestamp bounds (`mm:ss`) when citing a creative moment. Interpret measured engagement as measured; do not describe visual content that is not in the data or the media file. Segment rows exist only for selected video deliveries, not every video.

## Join map

```text
marketing_requests.case_id ──> case_scopes.case_id ──> case_scopes.scope_id
                                          │
                                          ├──> delivery_report.scope_id ──> delivery_report.ad_id ──> ads.ad_id
                                          │                                    │
                                          │                                    ├──> outcome_reports.delivery_id
                                          │                                    ├──> secondary_reports.delivery_id
                                          │                                    ├──> ab_tests.delivery_id
                                          │                                    └──> video_segment_metrics.delivery_id
                                          └──> ad_limits.scope_id (+ ads.ad_id)
marketing_requests.campaign_id ──> ads.campaign_id; campaign_briefs "Campaign ID"
```

`ads.ad_source = 'peer'` supplies benchmarks. Peer-only scopes are the rows with `case_scopes.case_id IS NULL`.

## Cutoff and status semantics

| Status | Rule |
|---|---|
| `confirmed` | Latest visible record has a value and no later settlement is outstanding |
| `pending` | Visible record exists but its value is `NULL` and `settles_on > as_of` (or the result is still expected) |
| `partial_window` | Visible value exists but `settles_on > as_of` covers only part of the measurement window |
| `unavailable` | No usable visible record (nothing published by cutoff, or denominator zero) |

Rules applied by the pipeline:

1. Drop every record with `reported_on > as_of`.
2. For repeated records per delivery/metric/event, keep the latest by `reported_on` (then the latest `effective_on` for limits).
3. Aggregate kept deliveries for a candidate `(ad_id, scope_id)` pair.
4. Never let a pending secondary metric pass: `meets_limit = null` and the candidate is excluded from funding.
5. `confirmed` secondary passes use the request's operator (`<=` / `>=`).

## Metric registry

| Objective | Formula | Unit | Better |
|---|---|---|---|
| `cost_per_outcome` | `sum(spend_usd) / count(success_event)` | USD | lower |
| `net_value` | `count * (outcome_value_usd − incentive_cost_usd) − sum(spend_usd)` | USD | higher |
| `max_confirmed_outcomes` | `count(success_event)` | count | higher |

- Secondary rate: `sum(numerator) / sum(denominator) * 100` over the latest visible report per delivery for the request's metric.
- Round reported values to 2 decimals; keep counts integral. Allocations are whole/2-decimal USD amounts not exceeding the cap.
- `unallocated_budget_usd = budget_usd − sum(allocation_usd)`; it is never negative.
- A candidate is fundable only if: scope `eligible = 1`, ad belongs to the request's campaign and `ad_source = 'campaign'`, the primary metric is confirmed, the secondary metric is confirmed and passes, and the cap is > 0.
- Greedy allocation: order fundable candidates by objective efficiency (`cost_per_outcome` ascending; `net_value` per dollar descending; `max_confirmed_outcomes` per dollar descending) and spend `min(remaining_budget, cap)` on each.

## Data quirks to handle

- **Cutoff discipline**: pending placeholder rows (e.g., `secondary-report_04`: numerator `NULL`, reported 2026-06-05, settles 2026-06-08) must not be replaced by rows published after `as_of`.
- **Revision history**: `ad_limits` and some reports have multiple versions; use only the latest visible/effective row.
- **Caps vs spend**: `scope.max_spend_usd` and `ad_limits.max_spend_usd` are booking ceilings; the tighter one wins. Historical `spend_usd` is not a cap.
- **Eligibility ≠ performance**: ineligible scopes may have attractive numbers; they still cannot receive funds.
- **Peer data**: use for benchmarks only; never allocate to `ad_source = 'peer'` or to scopes with `case_id NULL`.
- **Sparse fields**: `language`, `settles_on`, `measurement_definition`, and `video_starts` are often `NULL`; absence is not zero.
- **Request-only values**: some `net_value` questions state per-ad contribution values in prose (e.g., `$22 per qualifying unit for ad_09`) instead of `outcome_value_usd`, and some define projection rules ("whole qualifying outcomes", reservation alternatives). These must be parsed from `question` and recorded in the trace.
- **Creative claims**: cite a timestamp, image detail, or exact copy line from evidence; keep measured engagement separate from interpretation.
- **Multiple deliveries per candidate**: pool spend/outcomes/secondary only when their windows are comparable; report pending components rather than guessing.

## Output contract (authoritative header)

`case_id,allocations_json,unallocated_budget_usd,decision_metrics_json,creative_recommendations_json,comparisons_json,evidence_refs_json,rationale`

One row per request, UTF-8, LF line endings, compact JSON arrays. Field object shapes follow `dataset/output_json.md` (`ad_variant_id`, `scope.scope_id`, `primary`/`secondary` objects, comparison arms/varied/held_fixed, evidence `source_id`/`detail`).

## Trace and telemetry contract (OpenCode handoff)

- `code/traces/opencode/cases.jsonl`: exactly one JSON object per case, UTF-8, LF. Schema v1 requires `schema_version: "1"`, `case_id`, `as_of`, `source_ids` (IDs actually used), `metric_calculations`, `excluded_candidates`, `allocations`, and `validation_findings`. `allocations` uses the same array/object shape as `allocations_json`, including nested `scope.scope_id` and `allocation_usd`. Additional fields are allowed: `cutoff`, `media_inspection`, `creative_recommendations`, `comparisons`, and `llm` record the VLM inspection, prompt versions, and usage events for the case. No per-case `case_*.json` files remain.
- `code/run_manifest.json`: `models` is an array with one object per provider/model used: `provider`, `model`, `calls`, `input_tokens`, `output_tokens`, and `estimated_cost_usd`. `tokens` totals input/output and average per request; `cost` records the estimated total and per-request cost; `outputs` names the CSV and `cases.jsonl` and reports row/trace counts, checkpoint reuse, and media-cache hits. Telemetry comes from the final run that generated `output.csv`; cached media analyses are identified separately rather than counted as new calls.
- Generation contract: every selected case passes through a structured LLM plan call. When the case has relevant media, the LLM receives cached VLM inspection facts for the actual local image/video. Python remains authoritative for metric arithmetic, cutoff visibility, eligibility, caps, budget reconciliation, and final validation; the LLM cannot change allocations or metrics.

## Validation checklist

1. All `case_id`s covered exactly once; header matches; JSON cells are arrays.
2. Every allocation references an eligible scope and a campaign ad; sum ≤ budget; each ≤ effective cap.
3. Secondary status/value/limit/operator/`meets_limit` agree with the visible reports.
4. No post-cutoff record cited; pending is never reported as zero or pass.
5. Cost/timing fields included for proposed tests when the request supplies them.
6. Creative claims cite a source ID and exact timestamp/copy when applicable.
