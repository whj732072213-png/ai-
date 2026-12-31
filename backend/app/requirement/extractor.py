from typing import Literal

from pydantic import BaseModel, Field

from app.core.llm_client import LLMGenerationError, LLMUnavailableError, call_structured
from app.core.prompt import requirement_extraction_prompt
from app.requirement.chunker import Chunk, chunk_fingerprint


class ExtractedEvidence(BaseModel):
    quote: str
    section: str = ""
    page: int | None = None
    paragraph: int | None = None


class ExtractedRule(BaseModel):
    name: str
    description: str = ""
    rule_type: str = "business"
    is_explicit: bool = True
    needs_confirmation: bool = False
    reasoning_type: Literal["explicit", "inferred", "unknown"] = "explicit"
    # docs/plans/17 阶段一：规则级引文——与需求级证据同构，quote 必须逐字摘自块原文
    evidence: list[ExtractedEvidence] = Field(default_factory=list)


class ExtractedRequirement(BaseModel):
    module_name: str = ""
    title: str
    description: str = ""
    preconditions: list[str] = Field(default_factory=list)
    postconditions: list[str] = Field(default_factory=list)
    priority: str = "P2"
    confidence: float = 0.0
    reasoning_type: Literal["explicit", "inferred", "unknown"] = "inferred"
    rules: list[ExtractedRule] = Field(default_factory=list)
    evidence: list[ExtractedEvidence] = Field(default_factory=list)
    clarifications: list[str] = Field(default_factory=list)


class RequirementExtractionResult(BaseModel):
    requirements: list[ExtractedRequirement] = Field(default_factory=list)


def extract_from_chunk(
    chunk: Chunk,
    *,
    title: str = "",
    spec_hash: str = "",
    operation_id: str = "",
    fine_grained: bool = False,
    outline: str = "",
    doc_type: str = "",
    use_cache: bool = True,
) -> RequirementExtractionResult:
    system, user = requirement_extraction_prompt(
        title,
        chunk.section,
        chunk.page,
        chunk.text,
        prev_tail=getattr(chunk, "prev_tail", ""),
        fine_grained=fine_grained,
        doc_type=doc_type,
    )
    if outline:
        # docs/plans/16 Q3：全局大纲注入 user 提示（追加段，不改既有文案），纪律与 prev_tail 相同
        user = (
            user
            + "\n\n文档全局大纲（仅用于理解上下文，不得作为需求或证据来源）：\n"
            + outline
        )
    if not operation_id:
        # v5：operation_id 含块内容指纹——分块逻辑/内容变化后缓存 key 随之变化，杜绝错配命中；
        # 细化重抽用独立空间，与普通抽取缓存互不影响；大纲变化同样改变 key（内容寻址）。
        content_fp = chunk_fingerprint(chunk.text)
        outline_suffix = f"_o{chunk_fingerprint(outline)}" if outline else ""
        if getattr(chunk, "evidence_text", None) is not None:
            # docs/plans/31 P1-1：HTML/HTML 原型包独立命名空间，不动既有 v5；
            # 指纹覆盖模型上下文与 evidence_text（证据口径变化即缓存失效）。
            evidence_fp = chunk_fingerprint("\n".join(chunk.evidence_text))
            namespace = {"html": "requirement_html", "html_zip": "requirement_htmlzip"}.get(doc_type, "requirement_html")
            base = f"{namespace}_fine_v1" if fine_grained else f"{namespace}_v1"
            operation_id = f"{base}_{chunk.index}_{content_fp}_e{evidence_fp}{outline_suffix}"
        else:
            operation_id = (
                f"requirement_chunk_fine_v5_{chunk.index}_{content_fp}{outline_suffix}"
                if fine_grained
                else f"requirement_chunk_v5_{chunk.index}_{content_fp}{outline_suffix}"
            )
    try:
        result, _ = call_structured(
            system,
            user,
            RequirementExtractionResult,
            spec_hash=spec_hash,
            operation_id=operation_id,
            task_type="requirement_extraction",
            use_cache=use_cache,
        )
    except (LLMUnavailableError, LLMGenerationError):
        raise
    return result
