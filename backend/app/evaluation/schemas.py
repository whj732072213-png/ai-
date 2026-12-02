"""AI 评测中心 · Pydantic 输入输出 Schema（第一版仅规则型指标）。"""

from typing import Literal

from pydantic import BaseModel, Field

SOURCE_TYPES = ("generation_batch", "requirement", "manual_selection")
RULE_METRICS = ("structure_completeness", "association", "expected_verifiability", "duplicate_detection", "traceability")


class EvaluationRunIn(BaseModel):
    name: str = ""
    project_id: int
    source_type: Literal["generation_batch", "requirement", "manual_selection"]
    source_ref: str | None = None
    case_ids: list[int] = Field(default_factory=list)
    metrics: dict[str, bool] = Field(
        default_factory=lambda: {
            "structure_completeness": True,
            "association": True,
            "expected_verifiability": True,
            "duplicate_detection": True,
            "traceability": True,
        }
    )
    sample_limit: int = 200


class EvaluationReviewIn(BaseModel):
    human_review_status: Literal["approved", "misreport", "missed_report", "needs_info"]
    note: str = ""


class EvaluationSampleBrief(BaseModel):
    id: int
    run_id: int
    target_ref: str = ""
    overall_status: str = ""
    issue_codes: list[str] = Field(default_factory=list)
    human_review_status: str | None = None
    human_review_note: str = ""
