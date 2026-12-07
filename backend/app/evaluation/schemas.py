"""AI 评测中心 · Pydantic 输入输出 Schema（规则型指标 + docs/plans/17 阶段三金标/API/LLM 评审）。"""

from typing import Literal

from pydantic import BaseModel, Field

SOURCE_TYPES = ("generation_batch", "requirement", "manual_selection", "dataset", "document", "auto", "sampling")
RULE_METRICS = ("structure_completeness", "association", "expected_verifiability", "duplicate_detection", "traceability")
API_METRICS = ("contract_conformance", "request_completeness", "association", "traceability")
# docs/plans/29 阶段 1：评测对象通用化——需求/测试点接入同一评测框架；mixed 仅用于系统抽样任务
TARGET_TYPES = ("functional_testcase", "api_testcase", "requirement", "testpoint", "mixed")
REQUIREMENT_METRICS = ("structure", "evidence_traceable", "state_consistency", "duplicate")
TESTPOINT_METRICS = ("structure", "association", "expected_verifiable", "duplicate")


class EvaluationRunIn(BaseModel):
    name: str = ""
    project_id: int
    target_type: Literal["functional_testcase", "api_testcase", "requirement", "testpoint"] = "functional_testcase"
    source_type: Literal[
        "generation_batch", "requirement", "manual_selection", "dataset", "document", "auto", "sampling"
    ]
    source_ref: str | None = None
    case_ids: list[int] = Field(default_factory=list)
    metrics: dict[str, bool] = Field(
        default_factory=lambda: {
            "structure_completeness": True,
            "association": True,
            "expected_verifiability": True,
            "duplicate_detection": True,
            "traceability": True,
            "reference_match": True,
        }
    )
    # docs/plans/17 阶段三：LLM 评审开关——结论仅作复核建议，不自动批准
    judge: dict = Field(default_factory=lambda: {"enabled": False})
    sample_limit: int = 200


class EvaluationDatasetIn(BaseModel):
    name: str = ""
    description: str = ""
    project_id: int
    target_type: Literal["functional_testcase", "api_testcase", "requirement", "testpoint"] = "functional_testcase"
    case_ids: list[int] = Field(default_factory=list)
    sample_limit: int = 500


class EvaluationReviewIn(BaseModel):
    human_review_status: Literal["approved", "misreport", "missed_report", "needs_info"]
    note: str = ""
    # docs/plans/29 阶段 2：抽检实测耗时（分钟，可选）
    duration_minutes: int | None = None


class EvaluationSamplingIn(BaseModel):
    """docs/plans/29 阶段 2：每周抽样计划物化（惰性触发，无调度器）。"""

    project_id: int
    week: str | None = None


class RegressionIn(BaseModel):
    """docs/plans/29 阶段 4：缺陷回灌（短约束，不复制标准答案）。"""

    project_id: int
    document_id: int | None = None
    chain: Literal["requirement", "testpoint", "testcase"] = "requirement"
    kind: Literal["must_include", "must_not", "must_be_traceable", "must_be_testable"] = "must_include"
    note: str = ""
    evidence_quote: str = ""


class RegressionPatchIn(BaseModel):
    status: Literal["confirmed", "dismissed", "draft"]


class EvaluationSampleBrief(BaseModel):
    id: int
    run_id: int
    target_ref: str = ""
    overall_status: str = ""
    issue_codes: list[str] = Field(default_factory=list)
    human_review_status: str | None = None
    human_review_note: str = ""
