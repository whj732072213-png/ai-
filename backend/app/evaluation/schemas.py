"""AI 评测中心 · Pydantic 输入输出 Schema（规则型指标 + docs/plans/17 阶段三金标/API/LLM 评审）。"""

from typing import Literal

from pydantic import BaseModel, Field

SOURCE_TYPES = ("generation_batch", "requirement", "manual_selection", "dataset", "document", "auto", "sampling")
RULE_METRICS = ("structure_completeness", "association", "expected_verifiability", "duplicate_detection", "traceability")
# docs/plans/56：接口评测追溯拆三维度（contract_source/document_source/business_association）；
# 旧请求的单一 traceability 由 service.create_run 归一化转换为三指标（历史兼容）
API_METRICS = (
    "contract_conformance",
    "request_completeness",
    "association",
    "contract_source",
    "document_source",
    "business_association",
)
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
    # 新界面提交已经确认的对象。旧客户端仍按来源范围与上限解析。
    exact_selection: bool = False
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
    # docs/plans/52 D3：样本上限（1–500）。超过上限会被截断并在报告中暴露 scope_total/scope_truncated
    sample_limit: int = Field(200, ge=1, le=500)
    # docs/plans/55：校准池显式开关——抽样任务默认 True；普通评测默认 False（不自动进入校准池）
    calibration_eligible: bool = False


class EvaluationDatasetIn(BaseModel):
    name: str = ""
    description: str = ""
    project_id: int
    target_type: Literal["functional_testcase", "api_testcase", "requirement", "testpoint"] = "functional_testcase"
    case_ids: list[int] = Field(default_factory=list)
    sample_limit: int = 500


class EvaluationReviewIn(BaseModel):
    # docs/plans/52 D5：复核词表对齐「问题处理动作」——confirmed_issue=确认问题（可复现、值得防止）；
    # misreport=误报；missed_report=漏报；needs_info=暂时无法判断。approved 保留兼容历史数据。
    human_review_status: Literal["confirmed_issue", "confirmed_clean", "misreport", "missed_report", "needs_info", "approved"]
    note: str = ""
    # docs/plans/29 阶段 2：抽检实测耗时（分钟，可选）
    duration_minutes: int | None = None


class EvaluationSamplingIn(BaseModel):
    """docs/plans/29 阶段 2：每周抽样计划物化（惰性触发，无调度器）。"""

    project_id: int
    week: str | None = None
    judge_enabled: bool = True  # 保留旧客户端默认，页面明确传入用户选择


class RegressionIn(BaseModel):
    """docs/plans/29 阶段 4 + docs/plans/55：缺陷回灌（短约束，不复制标准答案）。

    chain=testcase 时用 case_type 限定功能/接口用例范围；
    kind=match_golden：金标对照型约束（复用 reference_match），不得偏离金标≠文本 must_include。
    """

    project_id: int
    document_id: int | None = None
    # docs/plans/56：match_golden 约束绑定的金标数据集（必选，校验项目/类型/样本）
    dataset_id: int | None = None
    chain: Literal["requirement", "testpoint", "testcase"] = "requirement"
    case_type: Literal["functional", "api"] | None = None
    kind: Literal["must_include", "must_not", "must_be_traceable", "must_be_testable", "match_golden"] = "must_include"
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


class EvaluationRecheckIn(BaseModel):
    dry_run: bool = True
    expected_fingerprint: str | None = None
