from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import date
from typing import Optional

from pydantic import ValidationError

from code.analysis import comparisons, creative
from code.generation import planner
from code.generation.llm import LLMClient, ModelError, UsageTracker
from code.generation.schemas import LLMPlan, json_schema
from code.generation.settings import Settings
from code.generation.vision import VISION_PROMPT_VERSION, VisionAnalyzer
from code.io.catalog import Catalog
from code.io.parse import number_out, round2
from code.models import Brief, Request, Scope

LLM_PROMPT_VERSION = "planner-v6"
CREATIVE_HINTS = (
    "opening",
    "video",
    "shot",
    "scene",
    "segment",
    "playback",
    "creative",
    "test",
    "copy",
    "headline",
    "cta",
    "edit",
    "new ad",
    "make an ad",
)
VIDEO_SUFFIXES = (".mp4", ".mov", ".m4v", ".webm")

SYSTEM = """You are a senior marketing analyst for a budget-allocation agent.
The Python system has already calculated every allocation, metric, status, cap, and
budget check. Those facts are authoritative and must not be changed. Your job is to
turn verified facts and real media inspection into structured creative recommendations,
comparison language, and a concise rationale. Use only the supplied evidence. Never
invent an ad, scope, report, comparison, timestamp, metric value, or post-cutoff result.
Return JSON only, matching the schema.
"""


@dataclass
class PlanResult:
    row: dict
    trace: dict
    usage_events: list[dict]


class CampaignPlanningAgent:
    def __init__(
        self,
        *,
        catalog: Catalog,
        settings: Settings,
        client: LLMClient,
        usage: UsageTracker,
        dataset_root,
    ):
        self.catalog = catalog
        self.settings = settings
        self.client = client
        self.usage = usage
        self.vision = VisionAnalyzer(client, dataset_root, settings.vision_cache)
        self.pipeline_version = "0.8.0"

    def signature(self, request: Request) -> str:
        payload = {
            "pipeline_version": self.pipeline_version,
            "llm_prompt_version": LLM_PROMPT_VERSION,
            "vision_prompt_version": VISION_PROMPT_VERSION,
            "vision_provider": self.settings.vision_provider,
            "vision_model": self.settings.vision_model,
            "planner_provider": self.settings.planner_provider,
            "planner_model": self.settings.planner_model,
            "fallback_provider": self.settings.fallback_provider,
            "fallback_vision_model": self.settings.fallback_vision_model,
            "fallback_planner_model": self.settings.fallback_planner_model,
            "request": _request_payload(request),
        }
        raw = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
        return hashlib.sha256(raw).hexdigest()

    def plan(self, request: Request, brief: Optional[Brief]) -> PlanResult:
        start = len(self.usage.events)
        per_ad_values = planner.parse_per_ad_values(request.question)
        candidates = planner.build_candidates(request, self.catalog, brief, per_ad_values)
        # Inspect campaign assets plus any ads present in the retrieved scopes.
        # VisionAnalyzer deduplicates each asset by ad ID and content hash.
        ads_to_inspect = {
            candidate.ad.ad_id: candidate.ad for candidate in candidates
        }
        ads_to_inspect.update(
            {
                ad.ad_id: ad
                for ad in self.catalog.ads.values()
                if ad.ad_source == "campaign" and ad.campaign_id == request.campaign_id
            }
        )
        media_results = {}
        for ad in sorted(ads_to_inspect.values(), key=lambda item: item.ad_id):
            if not ad.media_path:
                continue
            vision = self.vision.analyze(ad)
            if vision.error or vision.analysis is None:
                raise ModelError(
                    vision.error or f"vision returned no findings for {ad.ad_id}"
                )
            media_results[ad.ad_id] = vision
        allocations, unallocated = planner.allocate(request, candidates)
        decision_metrics = planner._decision_metrics(request, candidates)

        funded_keys = {
            (allocation["scope"]["scope_id"], allocation["ad_variant_id"])
            for allocation in allocations
        }
        funded = [candidate for candidate in candidates if candidate.key in funded_keys]
        pool = funded or [
            candidate
            for candidate in candidates
            if candidate.scope.eligible is not False
        ][:10]

        creative_requested = any(
            hint in (request.question or "").lower() for hint in CREATIVE_HINTS
        )
        creative_pool, media_inspection, allowed_sources = self._creative_pool(
            request, pool, funded_keys
        )
        media_inspection = [
            {
                "ad_variant_id": ad_id,
                "media_path": self.catalog.ads[ad_id].media_path,
                "summary": result.analysis.get("summary"),
                "analysis": result.analysis,
                "error": result.error,
                "cached": result.cached,
                "provider": result.provider,
                "model": result.model,
            }
            for ad_id, result in sorted(media_results.items())
        ]
        peer_creative = self._peer_creative(request, allowed_sources) if creative_requested else []

        draft_creative = creative.build_recommendation(
            [
                {
                    "ad": item["ad"],
                    "scope": item["scope"],
                    "deliveries": item["deliveries"],
                }
                for item in creative_pool
            ],
            self.catalog,
            request.as_of,
            request.question,
        )
        region = None
        if funded:
            region = funded[0].scope.region
        draft_analyzed = comparisons.analyzed_comparisons(
            request,
            [
                delivery
                for candidate in candidates
                for delivery in candidate.deliveries
            ],
            self.catalog,
        )
        draft_proposed = comparisons.proposed_comparison(
            draft_creative, request, region
        )

        context = self._context(
            request=request,
            brief=brief,
            candidates=candidates,
            allocations=allocations,
            unallocated=unallocated,
            decision_metrics=decision_metrics,
            creative_pool=creative_pool,
            peer_creative=peer_creative,
            draft_creative=draft_creative,
            draft_analyzed=draft_analyzed,
            draft_proposed=draft_proposed,
            creative_requested=creative_requested,
            media_inspection=media_inspection,
            media_results=media_results,
            ads_to_inspect=ads_to_inspect,
        )
        plan, llm_findings, suppressed_comparisons = self._generate(
            context,
            request=request,
            creative_pool=creative_pool,
            peer_creative=peer_creative,
            allowed_sources=allowed_sources,
            draft_analyzed=draft_analyzed,
        )

        creative_recs = [
            item.model_dump(exclude_none=True) for item in plan.creative_recommendations
        ]
        comparisons_out = [
            item.model_dump(exclude_none=True) for item in plan.comparisons
        ]
        analyzed = [item for item in comparisons_out if item["status"] == "analyzed"]
        proposed = [item for item in comparisons_out if item["status"] == "proposed"]

        evidence_refs = planner._evidence_refs(
            request,
            candidates,
            allocations,
            analyzed,
            creative_recs,
            self.catalog,
        )
        for item in media_inspection:
            if item.get("summary"):
                evidence_refs.append(
                    {
                        "source_id": item["ad_variant_id"],
                        "detail": f"Media inspection: {item['summary']}",
                    }
                )
        seen = set()
        deduped_refs = []
        for ref in evidence_refs:
            key = (ref.get("source_id"), ref.get("detail"))
            if key not in seen:
                seen.add(key)
                deduped_refs.append(ref)
        evidence_refs = deduped_refs

        row = {
            "case_id": request.case_id,
            "allocations_json": [
                {
                    "ad_variant_id": allocation["ad_variant_id"],
                    "scope": allocation["scope"],
                    "allocation_usd": allocation["allocation_usd"],
                }
                for allocation in allocations
            ],
            "unallocated_budget_usd": number_out(unallocated),
            "decision_metrics_json": decision_metrics,
            "creative_recommendations_json": creative_recs,
            "comparisons_json": comparisons_out,
            "evidence_refs_json": evidence_refs,
            "rationale": plan.rationale.strip(),
        }
        trace = planner._trace(
            request,
            brief,
            candidates,
            allocations,
            unallocated,
            analyzed,
            creative_recs,
            proposed,
            decision_metrics,
        )
        trace["schema_version"] = "1"
        source_ids = {
            str(ref["source_id"])
            for ref in evidence_refs
            if ref.get("source_id")
        }
        source_ids.update(item["ad_variant_id"] for item in media_inspection)
        for decision in trace["cutoff"]["decisions"]:
            source_ids.update(decision.get("outcome_source_ids") or [])
            source_ids.update(decision.get("secondary_source_ids") or [])
        trace["source_ids"] = sorted(source_ids)
        trace["metric_calculations"] = trace["metrics"]
        # Match the exact allocation shape serialized into output.csv.
        trace["allocations"] = [
            {
                "ad_variant_id": item["ad_variant_id"],
                "scope": {"scope_id": item["scope"]["scope_id"]},
                "allocation_usd": item["allocation_usd"],
            }
            for item in allocations
        ]
        trace["validation_findings"] = (
            list(trace["validation"].get("findings") or []) + llm_findings
        )
        trace["validation"]["llm_findings"] = llm_findings
        trace["validation"]["passed"] = not trace["validation_findings"]
        trace["suppressed_unsupported_model_comparisons"] = suppressed_comparisons
        trace["media_inspection"] = media_inspection
        trace["creative_recommendations"] = creative_recs
        trace["comparisons"] = comparisons_out
        trace["llm"] = {
            "planner_prompt_version": LLM_PROMPT_VERSION,
            "vision_prompt_version": VISION_PROMPT_VERSION,
            "planner_model": self.settings.planner_model,
            "vision_model": self.settings.vision_model,
            "usage": [event.to_dict() for event in self.usage.events[start:]],
        }
        usage_events = [
            event.to_dict() for event in self.usage.events[start:]
        ]
        return PlanResult(row=row, trace=trace, usage_events=usage_events)

    def _creative_pool(
        self,
        request: Request,
        pool,
        funded_keys: set[tuple[str, str]],
    ):
        items = []
        inspection = []
        allowed: dict[str, str] = {}
        for candidate in pool:
            vision = self.vision.analyze(candidate.ad)
            if candidate.ad.media_path and vision.error:
                raise ModelError(vision.error)
            segments = self._segments(candidate.deliveries, request.as_of)
            allowed_sources = [candidate.ad.ad_id] + [
                segment["segment_report_id"] for segment in segments
            ]
            for source_id in allowed_sources:
                allowed[source_id] = candidate.ad.ad_id
            item = {
                "ad": candidate.ad,
                "scope": candidate.scope,
                "deliveries": candidate.deliveries,
                "funded": candidate.key in funded_keys,
                "primary": round2(candidate.primary),
                "primary_status": candidate.primary_status,
                "secondary": round2(candidate.secondary.value),
                "secondary_status": candidate.secondary_status,
                "secondary_meets_limit": candidate.meets_limit,
                "cap_usd": round2(candidate.cap),
                "vision": vision.analysis,
                "citation_ids": allowed_sources,
                "segments": segments,
            }
            items.append(item)
            inspection.append(
                {
                    "ad_variant_id": candidate.ad.ad_id,
                    "media_path": candidate.ad.media_path,
                    "summary": (vision.analysis or {}).get("summary"),
                    "error": vision.error,
                    "cached": vision.cached,
                    "provider": self.settings.vision_provider,
                    "model": self.settings.vision_model,
                }
            )
        return items, inspection, allowed

    def _peer_creative(
        self, request: Request, allowed: dict[str, str]
    ) -> list[dict]:
        items = []
        for ad in sorted(self.catalog.ads.values(), key=lambda item: item.ad_id):
            if ad.ad_source != "peer":
                continue
            vision = self.vision.analyze(ad)
            if ad.media_path and vision.error:
                raise ModelError(vision.error)
            allowed[ad.ad_id] = ad.ad_id
            items.append(
                {
                    "ad_variant_id": ad.ad_id,
                    "brand": ad.brand,
                    "ad_copy": ad.ad_copy,
                    "cta": ad.cta,
                    "media_path": ad.media_path,
                    "vision": vision.analysis,
                    "citation_ids": [ad.ad_id],
                    "vision_error": vision.error,
                }
            )
        return items

    def _segments(self, deliveries, as_of: date) -> list[dict]:
        rows = []
        for delivery in deliveries:
            for segment in self.catalog.segments_by_delivery.get(
                delivery.delivery_id, []
            ):
                if segment.reported_on is None or segment.reported_on > as_of:
                    continue
                rows.append(
                    {
                        "segment_report_id": segment.segment_report_id,
                        "delivery_id": delivery.delivery_id,
                        "start": _timestamp(segment.segment_start_ms),
                        "end": _timestamp(segment.segment_end_ms),
                        "playbacks_at_start": segment.playbacks_at_start,
                        "playbacks_at_end": segment.playbacks_at_end,
                        "cta_clicks": segment.cta_clicks,
                    }
                )
        rows.sort(key=lambda item: (item["start"], item["end"], item["segment_report_id"]))
        return rows

    def _context(
        self,
        *,
        request: Request,
        brief: Optional[Brief],
        candidates,
        allocations: list[dict],
        unallocated: float,
        decision_metrics: list[dict],
        creative_pool: list[dict],
        peer_creative: list[dict],
        draft_creative: list[dict],
        draft_analyzed: list[dict],
        draft_proposed: list[dict],
        creative_requested: bool,
        media_inspection: list[dict],
        media_results: dict,
        ads_to_inspect: dict,
    ) -> dict:
        candidate_rows = []
        for candidate in candidates:
            candidate_rows.append(
                {
                    "ad_variant_id": candidate.ad.ad_id,
                    "scope_id": candidate.scope.scope_id,
                    "scope": _scope_payload(candidate.scope),
                    "ad_copy": candidate.ad.ad_copy,
                    "cta": candidate.ad.cta,
                    "media_path": candidate.ad.media_path,
                    "ad_source": candidate.ad.ad_source,
                    "campaign_id": candidate.ad.campaign_id,
                    "fundable": candidate.fundable,
                    "exclusion_reasons": candidate.exclusion_reasons,
                    "spend_usd": round2(candidate.spend),
                    "primary": round2(candidate.primary),
                    "primary_status": candidate.primary_status,
                    "secondary": round2(candidate.secondary.value),
                    "secondary_status": candidate.secondary_status,
                    "secondary_meets_limit": candidate.meets_limit,
                    "cap_usd": round2(candidate.cap),
                    "cap_sources": candidate.cap_sources,
                    "media_findings": (
                        media_results[candidate.ad.ad_id].analysis
                        if candidate.ad.ad_id in media_results
                        else None
                    ),
                }
            )
        return {
            "case_id": request.case_id,
            "campaign_id": request.campaign_id,
            "question": request.question,
            "as_of": request.as_of.isoformat(),
            "decision_deadline": (
                request.decision_deadline.isoformat()
                if request.decision_deadline
                else None
            ),
            "budget_usd": request.budget_usd,
            "objective": request.objective,
            "success_event": request.success_event,
            "outcome_value_usd": request.outcome_value_usd,
            "incentive_cost_usd": request.incentive_cost_usd,
            "secondary": {
                "metric": request.secondary_metric,
                "operator": request.secondary_operator,
                "limit_pct": request.secondary_limit_pct,
            },
            "brief": (
                {
                    "brand": brief.brand,
                    "title": brief.title,
                    "about": brief.about,
                    "total_budget_usd": brief.total_budget_usd,
                    "testing_allowance_usd": brief.testing_allowance_usd,
                    "decision_deadline_note": brief.decision_deadline_note,
                }
                if brief
                else None
            ),
            "python_verified_plan": {
                "allocations": allocations,
                "unallocated_budget_usd": unallocated,
                "decision_metrics": decision_metrics,
            },
            "candidates": candidate_rows,
            "campaign_media_findings": [
                {
                    "ad_variant_id": ad_id,
                    "ad_copy": ad.ad_copy,
                    "cta": ad.cta,
                    "media_findings": media_results[ad_id].analysis,
                }
                for ad_id, ad in sorted(ads_to_inspect.items())
                if ad_id in media_results
            ],
            "creative_requested_by_question": creative_requested,
            "creative_pool": [
                {
                    "ad_variant_id": item["ad"].ad_id,
                    "funded": item["funded"],
                    "scope": _scope_payload(item["scope"]),
                    "ad_copy": item["ad"].ad_copy,
                    "cta": item["ad"].cta,
                    "media_path": item["ad"].media_path,
                    "primary": item["primary"],
                    "primary_status": item["primary_status"],
                    "secondary": item["secondary"],
                    "secondary_status": item["secondary_status"],
                    "secondary_meets_limit": item["secondary_meets_limit"],
                    "cap_usd": item["cap_usd"],
                    "vision": item["vision"],
                    "citation_ids": item["citation_ids"],
                    "segments": item["segments"],
                }
                for item in creative_pool
            ],
            "peer_creative": peer_creative,
            "draft_creative": draft_creative,
            "completed_comparisons_draft": draft_analyzed,
            "proposed_comparison_draft": draft_proposed,
            "media_inspection_errors": [
                {
                    "ad_variant_id": item["ad_variant_id"],
                    "error": item["error"],
                }
                for item in media_inspection
                if item.get("error")
            ],
        }

    def _generate(
        self,
        context: dict,
        *,
        request: Request,
        creative_pool: list[dict],
        peer_creative: list[dict],
        allowed_sources: dict[str, str],
        draft_analyzed: list[dict],
    ) -> tuple[LLMPlan, list[str], list[str]]:
        base_prompt = self._prompt(context)
        errors: list[str] = []
        suppressed: list[str] = []
        allowed_comparison_ids = {item["comparison_id"] for item in draft_analyzed}
        for _ in range(3):
            prompt = base_prompt
            if errors:
                prompt += (
                    "\n\nThe previous output failed validation. Correct these issues:\n- "
                    + "\n- ".join(errors[-5:])
                )
            try:
                response = self.client.generate_json(
                    prompt=prompt,
                    schema=json_schema(LLMPlan),
                    schema_name="campaign_plan",
                    system=SYSTEM,
                    purpose="planner",
                )
                plan = LLMPlan.model_validate(response.data)
                # The model may emit plausible-looking completed tests that are not
                # present in the retrieved evidence. Preserve only Python-verified IDs.
                grounded = []
                seen_ids = set()
                for item in plan.comparisons:
                    if item.status != "analyzed":
                        grounded.append(item)
                        continue
                    if item.comparison_id not in allowed_comparison_ids:
                        suppressed.append(str(item.comparison_id))
                        continue
                    if item.comparison_id in seen_ids:
                        suppressed.append(f"duplicate:{item.comparison_id}")
                        continue
                    seen_ids.add(item.comparison_id)
                    grounded.append(item)
                if len(grounded) != len(plan.comparisons):
                    plan = plan.model_copy(update={"comparisons": grounded})
                findings = self._validate_plan(
                    plan=plan,
                    request=request,
                    creative_pool=creative_pool,
                    peer_creative=peer_creative,
                    allowed_sources=allowed_sources,
                    draft_analyzed=draft_analyzed,
                )
                if findings:
                    errors = findings
                    continue
                return plan, findings, sorted(set(suppressed))
            except (ValidationError, ValueError, ModelError) as exc:
                errors = [str(exc)]
                message = errors[0].lower()
                if "http 429" in message or "http 402" in message or "quota exceeded" in message:
                    break
        raise RuntimeError("LLM plan failed validation: " + " | ".join(errors))

    def _validate_plan(
        self,
        *,
        plan: LLMPlan,
        request: Request,
        creative_pool: list[dict],
        peer_creative: list[dict],
        allowed_sources: dict[str, str],
        draft_analyzed: list[dict],
    ) -> list[str]:
        findings: list[str] = []
        if len(plan.creative_recommendations) > 2:
            findings.append("more than two creative recommendations")
        pool_ids = {item["ad"].ad_id for item in creative_pool}
        for rec in plan.creative_recommendations:
            if rec.ad_variant_id is not None and rec.ad_variant_id not in pool_ids:
                findings.append(
                    f"creative recommendation uses unfundable ad {rec.ad_variant_id}"
                )
            if rec.source_id is None:
                findings.append("creative recommendation is missing source_id")
            elif rec.source_id not in allowed_sources:
                findings.append(
                    f"creative recommendation cites unknown source {rec.source_id}"
                )
            elif (
                rec.ad_variant_id is not None
                and allowed_sources.get(rec.source_id) != rec.ad_variant_id
            ):
                findings.append(
                    f"source {rec.source_id} does not support ad {rec.ad_variant_id}"
                )
            if not rec.reference:
                findings.append("creative recommendation is missing reference")
            if not rec.proposed_change.strip():
                findings.append("creative recommendation is missing proposed_change")

        expected = {item["comparison_id"]: item for item in draft_analyzed}
        got = {
            item.comparison_id: item
            for item in plan.comparisons
            if item.status == "analyzed"
        }
        if set(got) != set(expected):
            findings.append(
                "analyzed comparison IDs do not match completed comparisons: "
                f"expected {sorted(expected)}, got {sorted(got)}"
            )
        for comparison_id, item in got.items():
            draft = expected.get(comparison_id)
            if draft is None:
                continue
            if item.arms != draft["arms"]:
                findings.append(f"comparison {comparison_id} changed arm IDs")
            if set(item.held_fixed) != set(draft["held_fixed"]):
                findings.append(f"comparison {comparison_id} changed held_fixed")
            if set(item.varied) != set(draft["varied"]):
                findings.append(f"comparison {comparison_id} changed varied")
            if not item.finding:
                findings.append(f"comparison {comparison_id} is missing finding")

        proposed = [item for item in plan.comparisons if item.status == "proposed"]
        if len(proposed) > 1:
            findings.append("more than one proposed comparison")
        if plan.creative_recommendations and not proposed:
            findings.append("creative recommendation lacks a proposed comparison")
        for item in proposed:
            if not item.decision_rule:
                findings.append("proposed comparison lacks decision_rule")
            elif not _mentions_metric(item.decision_rule, request.secondary_metric):
                findings.append("proposed decision_rule omits the secondary metric")
            elif f"{request.secondary_limit_pct:g}" not in item.decision_rule:
                findings.append("proposed decision_rule omits the secondary limit")
            if not item.held_fixed:
                findings.append("proposed comparison lacks held_fixed")
        if len(plan.rationale.strip()) < 40:
            findings.append("rationale is too short")
        return findings

    def _prompt(self, context: dict) -> str:
        return f"""Build the creative, comparison, and rationale fields for this case.

VERIFIED CONTEXT (JSON):
{json.dumps(context, ensure_ascii=False, separators=(",", ":"))}

Rules:
1. Do not change the Python allocation, metrics, statuses, caps, or budget arithmetic.
2. Creative recommendations:
   - Recommend an edit only when the question asks for a creative/test decision, or when
     a concrete media detail in `creative_pool` or `peer_creative` would materially change
     what to fund or test. Otherwise return [].
   - Use actual media findings, not guesses. Cite a `citation_ids` value in source_id.
   - ad_variant_id must be a creative_pool ad ID, or null for a new idea. Never use a peer ad
     as the funded ad. Peer media may inform a new idea.
   - reference must be an exact timestamp or a short exact copy/on-screen line.
   - Keep 0-2 recommendations; one is preferred.
3. Comparisons:
   - The only completed comparison IDs allowed are exactly:
     {json.dumps([item['comparison_id'] for item in context['completed_comparisons_draft']])}.
     If that list is empty, return no analyzed comparisons. Never create or infer a completed test.
   - Every item in completed_comparisons_draft must appear exactly once as analyzed.
     Preserve its comparison_id, arms, varied, and held_fixed. Rewrite finding as a clear
     sentence using its verified numbers, including both arms, the primary result, whether
     each arm met the secondary limit, and pending/unavailable results.
   - If there are creative recommendations, add exactly one proposed comparison with
     comparison_id null. Compare the current creative with the recommended edit, list what
     changes, and hold the audience, copy, CTA, offer, placement, dates, and spend fixed.
     decision_rule must name the primary objective and the secondary metric with its limit.
   - If the request gives test prices or a result deadline, include estimated_cost_usd,
     available_for_test_usd, fits_budget, fits_deadline, timing, or sample_size as applicable.
   - If neither a completed comparison nor a creative recommendation applies, use [].
4. rationale: 2-4 sentences explaining funded ads, the objective, the secondary limit,
   exclusions that change the plan, and why money remains unallocated. Do not use any number
   that is not in the verified context.
5. Return only JSON matching the schema.
"""


def _mentions_metric(text: str, metric: str) -> bool:
    def tokens(value: str) -> set[str]:
        return {
            token
            for token in re.findall(r"[a-z0-9]+", value.lower())
            if token not in {"rate", "pct", "percent", "per", "the", "and", "of"}
        }

    wanted = tokens(metric)
    found = tokens(text)
    if not wanted:
        return True
    if wanted <= found:
        return True
    stems = {token.rstrip("s") for token in found}
    matched = sum(1 for token in wanted if token in found or token.rstrip("s") in stems)
    return matched >= max(1, len(wanted) - 1)


def _scope_payload(scope: Scope) -> dict:
    return {
        "scope_id": scope.scope_id,
        "country": scope.country,
        "region": scope.region,
        "audience": scope.audience,
        "platform": scope.platform,
        "channel": scope.channel,
        "device": scope.device,
        "os": scope.os,
        "language": scope.language,
        "age_band": scope.age_band,
        "eligible": scope.eligible,
        "max_spend_usd": scope.max_spend_usd,
    }


def _request_payload(request: Request) -> dict:
    return {
        "case_id": request.case_id,
        "campaign_id": request.campaign_id,
        "question": request.question,
        "as_of": request.as_of.isoformat(),
        "decision_deadline": (
            request.decision_deadline.isoformat()
            if request.decision_deadline
            else None
        ),
        "budget_usd": request.budget_usd,
        "objective": request.objective,
        "success_event": request.success_event,
        "outcome_value_usd": request.outcome_value_usd,
        "incentive_cost_usd": request.incentive_cost_usd,
        "secondary_metric": request.secondary_metric,
        "secondary_operator": request.secondary_operator,
        "secondary_limit_pct": request.secondary_limit_pct,
    }


def _timestamp(milliseconds: int) -> str:
    seconds = max(0, milliseconds // 1000)
    return f"{seconds // 60:02d}:{seconds % 60:02d}"
