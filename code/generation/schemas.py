from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator


class VisionMoment(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start: str = Field(description="Timestamp from the start of the media, mm:ss.")
    end: str = Field(description="End timestamp from the start of the media, mm:ss.")
    description: str = Field(description="What is visible or audible in this window.")


class VisionAnalysis(BaseModel):
    model_config = ConfigDict(extra="forbid")

    summary: str = Field(description="One factual sentence about the media.")
    opening: str = Field(description="What happens in the opening seconds.")
    visuals: list[str] = Field(description="People, products, objects, and settings seen.")
    on_screen_text: list[str] = Field(description="Exact visible text, or an empty list.")
    audio: str = Field(description="Speech, music, or sound, or 'none'.")
    cta: str = Field(description="How the call to action appears in the creative.")
    moments: list[VisionMoment] = Field(description="Timestamped scenes worth testing.")
    test_opportunity: str = Field(description="One concrete creative element to test.")


class CreativeRecommendation(BaseModel):
    model_config = ConfigDict(extra="allow")

    ad_variant_id: Optional[str] = None
    element: str = Field(min_length=1)
    proposed_change: str = Field(min_length=1)
    reference: str = Field(min_length=1)
    reason: Optional[str] = None
    source_id: str = Field(min_length=1)


class Comparison(BaseModel):
    model_config = ConfigDict(extra="allow")

    status: Literal["analyzed", "proposed"]
    comparison_id: Optional[str] = None
    arms: list[str]
    varied: list[str]
    held_fixed: list[str]
    finding: Optional[str] = None
    decision_rule: Optional[str] = None
    estimated_cost_usd: Optional[float] = None
    available_for_test_usd: Optional[float] = None
    fits_budget: Optional[bool] = None
    fits_deadline: Optional[bool] = None
    timing: Optional[str] = None
    sample_size: Optional[str] = None

    @model_validator(mode="after")
    def _required_prose(self) -> "Comparison":
        if self.status == "analyzed":
            if not self.comparison_id:
                raise ValueError("analyzed comparisons require comparison_id")
            if not self.finding:
                raise ValueError("analyzed comparisons require finding")
        else:
            if self.comparison_id is not None:
                raise ValueError("proposed comparisons require null comparison_id")
            if not self.decision_rule:
                raise ValueError("proposed comparisons require decision_rule")
        if len(self.arms) < 2:
            raise ValueError("comparisons require at least two arms")
        if not self.varied:
            raise ValueError("comparisons require a varied list")
        return self


class LLMPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    creative_recommendations: list[CreativeRecommendation] = Field(default_factory=list)
    comparisons: list[Comparison] = Field(default_factory=list)
    rationale: str = Field(min_length=1)


def json_schema(model: type[BaseModel]) -> dict[str, Any]:
    return model.model_json_schema()
