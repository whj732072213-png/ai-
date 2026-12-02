import hashlib

from typing import Literal

from pydantic import BaseModel, Field

from app.core.llm_client import LLMGenerationError, LLMUnavailableError, call_structured
from app.core.prompt import requirement_extraction_prompt
from app.requirement.chunker import Chunk


def _chunk_fingerprint(text: str) -> str:
    """块文本内容指纹：缓存 key 必须随内容变化，避免分块逻辑演进后同 index 不同内容错误命中旧缓存。"""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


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
) -> RequirementExtractionResult:
    system, user = requirement_extraction_prompt(
        title, chunk.section, chunk.page, chunk.text, prev_tail=getattr(chunk, "prev_tail", ""), fine_grained=fine_grained
    )
    if not operation_id:
        # v5：operation_id 含块内容指纹——分块逻辑/内容变化后缓存 key 随之变化，杜绝错配命中；
        # 细化重抽用独立空间，与普通抽取缓存互不影响。
        content_fp = _chunk_fingerprint(chunk.text)
        operation_id = (
            f"requirement_chunk_fine_v5_{chunk.index}_{content_fp}"
            if fine_grained
            else f"requirement_chunk_v5_{chunk.index}_{content_fp}"
        )
    try:
        result, _ = call_structured(
            system,
            user,
            RequirementExtractionResult,
            spec_hash=spec_hash,
            operation_id=operation_id,
            task_type="requirement_extraction",
        )
    except (LLMUnavailableError, LLMGenerationError):
        raise
    return result
