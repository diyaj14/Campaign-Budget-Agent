# Software Requirements Analysis — Are the Campaigns Working?

## 1. Purpose and outcome

Build a reproducible campaign decision agent for the December 2026 Orchestrate challenge. For each of 500 scored requests across 30 campaigns, it must recommend which eligible ad variants to fund, in which approved scopes, and how much of the remaining budget to allocate. Recommendations must reflect the client's primary objective, secondary-metric limit, evidence cutoff, campaign and ad constraints, and any requested creative or experiment advice.

The system must also produce an auditable evaluation: one verdict per scored case, with the evidence and checks supporting that verdict. The kickoff pack currently has empty Python and evaluator files, so the implementation can start from a clean design in `code/`.

## 2. Stakeholders and use cases

- **Marketing decision maker:** needs a defensible allocation, a clear reason, and explicit uncertainty.
- **Campaign analyst:** needs comparable evidence by market, audience, placement, ad, creative, and reporting window.
- **Challenge reviewer:** needs the exact CSV contract, traceable claims, reproducible generation, and per-case evaluator findings.
- **Operator:** needs a single documented run command, safe handling of credentials, and visible model usage/cost.

Primary use case: load a request; retrieve its brief, scopes, delivery/outcome/secondary evidence, relevant tests, ad limits, and creative material; create a constrained plan; serialize it; and evaluate it.

## 3. Scope

### In scope

- All scored requests in `dataset/marketing_requests.csv` and every campaign brief and SQLite dataset referenced by `problem_statement.md`.
- Delivery and outcome comparisons at the relevant placement/scope, while keeping audience, offer, dates, and measurement windows visible.
- Creative inspection when a copy, image, video, or video segment could change the recommendation.
- Completed A/B test interpretation and, where evidence is insufficient and the request warrants it, a proposed future test.
- Exact output generation, deterministic validation, evidence traces, evaluator reports, and run-level token/cost reporting.

### Out of scope

- Editing source kickoff inputs or manually patching generated allocation rows.
- Treating competitor ads as causal evidence or as direct allocation candidates unless the source data explicitly makes them eligible.
- Using evidence published after a request's `as_of` date for today's decision.
- Spending the future experiment budget as if it were a current rollout allocation.
- Uploading/finalizing a submission as part of the local analysis engine.

## 4. Inputs and business rules

### Request record

Each row contains `case_id`, `campaign_id`, a natural-language question, `as_of`, `decision_deadline`, `budget_usd`, `objective`, `success_event`, optional outcome value/incentive cost, and a secondary metric/operator/limit. The request is the authority for its decision date and remaining budget; the campaign brief supplies the shared goal, audience, qualifying outcome, and campaign-level context.

### Evidence sources

- `case_scopes.sqlite`: scopes, eligible markets/audiences/placements, and scope spending limits.
- `ad_limits.sqlite`: ad-level spending or fulfillment restrictions.
- `ads.sqlite` and `media/`: ad catalog, campaign/peer identity, copy, CTA, and image/video assets.
- `delivery_report.sqlite`: delivery-level impressions, engagement, dates, and spend.
- `outcome_reports.sqlite`: funnel/qualifying outcomes, publication dates, and measurement definitions.
- `secondary_reports.sqlite`: secondary metric numerators/denominators and review windows.
- `ab_tests.sqlite`: completed test design and delivery-to-arm mapping.
- `video_segment_metrics.sqlite`: selected video segment boundaries and engagement counts.

Join requests to scopes by `case_id`, deliveries by `scope_id`, and briefs by `campaign_id`; use `ad_id` to connect delivery records to the catalog and delivery IDs to connect to their reports/test arms. Confirm actual column names and key cardinalities during schema discovery before implementation.

### Decision rules

1. Only evidence available by `as_of` supports a current allocation. A report arriving later is `pending`, not confirmed.
2. Respect client eligibility, scope caps, ad caps, remaining campaign budget, and the secondary-metric operator/limit.
3. Do not infer a causal creative effect from a comparison that changes multiple factors. Credit a specific creative element only if the test isolates it; otherwise describe the full-arm difference.
4. Compare primary and secondary metrics together. A primary-metric winner that violates the secondary guardrail is not automatically fundable.
5. Distinguish a confirmed zero from missing/zero-denominator data. Preserve values as `0`, `null`, or a status (`confirmed`, `pending`, `unavailable`, `partial_window`, `projected`) as appropriate.
6. Recommend only evidence-supported rollout spend. Leave unsupported or constrained budget unallocated and explain what additional result could change the plan.
7. A proposed test must specify arms, varied factors, held-fixed factors, a decision rule, cost feasibility when prices are supplied, and deadline feasibility when a result date is supplied. Test costs are evaluated against budget after rollout; they do not reduce `unallocated_budget_usd`.
8. Use peer performance only as a benchmark when goal, audience, and measurement window are comparable.

## 5. Functional requirements

| ID | Requirement | Priority |
|---|---|---|
| FR-01 | Load and validate all 500 request rows, preserve the provided input files, and produce one result for each unique `case_id`. | Must |
| FR-02 | Retrieve the correct campaign brief and case scopes, then gather only related ads, deliveries, reports, limits, comparisons, and creative assets. | Must |
| FR-03 | Enforce temporal cutoffs on delivery dates, report publication dates, test completion, and secondary review windows; mark late or incomplete evidence. | Must |
| FR-04 | Calculate each request's primary objective from the named `success_event` and the authoritative report definitions; carry the numerator, denominator, spend, unit, and window needed to audit calculations. | Must |
| FR-05 | Calculate the requested secondary metric from its underlying counts and apply the request's operator and limit without treating missing evidence as a pass. | Must |
| FR-06 | Interpret completed comparisons using their arm assignments; explain both primary and secondary movement, pending outcomes, pooled delivery support, and limits on causal attribution. | Must |
| FR-07 | Inspect relevant copy/media/segments and support each creative claim with the exact copy, image detail, timestamp, and source ID when applicable. | Must |
| FR-08 | Create eligible allocations within all caps and budget; support objective-specific ranking and leave unsupported funds unallocated. | Must |
| FR-09 | Propose a future test only when useful; state arms, what varies/holds fixed, switch rule, cost fit, sample/timing caveats, and deadline fit as applicable. | Must |
| FR-10 | Emit exactly the prescribed eight CSV columns in order, with JSON arrays in every `_json` field, valid escaping, and valid status/null semantics. | Must |
| FR-11 | Validate arithmetic, eligibility, constraints, evidence references, JSON structure, and case coverage before accepting a row. | Must |
| FR-12 | Produce a per-case evaluation verdict and evidence path, plus a final run token/cost report for the run that generated `output.csv`. | Must |
| FR-13 | Record enough structured agent trace and tool/model metadata to reproduce and review each decision. | Should |

## 6. Non-functional requirements

- **Correctness:** no post-cutoff evidence, unsupported metric values, invalid scope/ad spend, budget overrun, or fabricated source IDs.
- **Auditability:** every material claim links to source IDs; preserve formulas, report status, denominators, and comparison caveats in internal traces.
- **Determinism:** calculations, constraint checks, CSV ordering, and serialization are deterministic; model-generated prose may vary but is validated against structured facts.
- **Reproducibility:** one documented command regenerates output from untouched inputs; record dependency/model versions and usage.
- **Robustness:** a missing report or asset produces an explicit unavailable status and conservative allocation rather than a crash or guessed result.
- **Efficiency:** cache campaign-level/static lookups, batch only where evidence boundaries remain explicit, and reserve multimodal/model calls for cases where they can affect decisions.
- **Security:** no credentials in source, logs, traces, or archives; use environment variables or local secret stores.

## 7. Acceptance criteria

1. `output.csv` has the exact header from `dataset/output.csv` and exactly 500 data records, covering all scored case IDs once.
2. Every JSON cell parses to an array of objects; empty lists are `[]`; missing values are `null`; measured zeros remain numeric zero.
3. For every case, allocation sums do not exceed request budget or any applicable scope/ad limit, and reported unallocated budget equals budget minus rollout allocations.
4. Every allocation is eligible and supported by evidence available by `as_of`; failed or unknown secondary guardrails do not silently pass.
5. Outcome and rate metrics can be recomputed from cited source reports and their correct definitions/windows.
6. Completed tests report both arms and avoid attributing effects to uncontrolled differences; proposed tests pass specified budget/timing checks.
7. Every scored case has an evaluator verdict, including reason and relevant evidence/retrieval steps; usage report matches the output-generating run.
8. Submission archives contain only intended artifacts and no credentials, source kickoff inputs, caches, or unrelated files.

## 8. Open decisions and risks

- The SQLite table/column inventory is now documented in the technical blueprint. Confirm report snapshot/settlement semantics and event definitions with the data dictionary before finalizing metric formulas.
- Some objective/secondary metric names are specialized. Build a metric registry keyed by `success_event` and `secondary_metric`; do not assume every rate is a generic click-through or conversion rate.
- Sparse, pending, or short-window evidence may make a conservative partial allocation or no allocation the correct result.
- Text/image/video interpretation can be expensive or ambiguous. Only inspect relevant assets, cite exact evidence, and keep model conclusions separate from measured outcomes.
- Confirm the challenge runner/API contract and available model/provider at implementation kickoff; local files alone do not establish credentials, endpoint, or runtime limits.
