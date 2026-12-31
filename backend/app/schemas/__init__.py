from typing import Any, Literal

from pydantic import BaseModel, Field


class Assertion(BaseModel):
    type: Literal["status_code", "status_not_in", "jsonpath", "json_schema", "schema", "contains"]
    expect: Any = None
    path: str | None = None


class RequestSpec(BaseModel):
    method: str
    path: str
    path_template: str | None = None
    path_params: dict[str, Any] = Field(default_factory=dict)
    headers: dict[str, str] = Field(default_factory=dict)
    query: dict[str, Any] = Field(default_factory=dict)
    body: Any = None
    mutation: dict[str, Any] | None = None


class TestCaseModel(BaseModel):
    __test__ = False

    name: str
    level: Literal["P0", "P1", "P2", "P3"] = "P1"
    type: str = "positive"
    request: RequestSpec
    assertions: list[Assertion] = Field(default_factory=list)
    preconditions: list[str] = Field(default_factory=list)


class LLMPoint(BaseModel):
    title: str
    description: str = ""
    priority: Literal["P0", "P1", "P2", "P3"] = "P2"
    category: str = "business"


class LLMPointList(BaseModel):
    points: list[LLMPoint] = Field(default_factory=list)


class LLMCaseList(BaseModel):
    cases: list[TestCaseModel] = Field(default_factory=list)


class RequirementPoint(BaseModel):
    title: str
    description: str = ""
    priority: Literal["P0", "P1", "P2", "P3"] = "P2"
    category: str = "business"
    expected_behavior: str = ""
    reasoning_type: Literal["explicit", "inferred", "unknown"] = "inferred"

    # Request-local aliases, never database ids. Verify exact quotes server-side.
    rule_keys: list[str] = Field(default_factory=list)
    rule_quotes: dict[str, str] = Field(default_factory=dict)


class RequirementPointList(BaseModel):
    points: list[RequirementPoint] = Field(default_factory=list)


class RequirementReviewFinding(BaseModel):
    kind: Literal["inconsistency", "ambiguity", "infeasible", "incomplete"] = "incomplete"
    question: str
    reason: str = ""
    severity: Literal["high", "medium", "low"] = "medium"


class RequirementReviewResult(BaseModel):
    findings: list[RequirementReviewFinding] = Field(default_factory=list)


class EvaluationJudgeFinding(BaseModel):
    """docs/plans/17 阶段三：LLM 评审结论条目——quote 必须逐字摘自目标/金标快照原文，否则丢弃。"""
    issue: str
    severity: Literal["high", "medium", "low"] = "medium"
    quote: str = ""


class EvaluationJudgeResult(BaseModel):
    findings: list[EvaluationJudgeFinding] = Field(default_factory=list)
