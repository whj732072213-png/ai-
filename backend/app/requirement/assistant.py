"""Local-only structured handoff from a coding assistant. No model call or execution.

Run from backend with python -m app.requirement.assistant FILE. The default
runs the real services in a transaction and discards it. See docs/05.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import unicodedata
from pathlib import Path
from typing import Annotated, Literal

from pydantic import AfterValidator, Field, ValidationError, model_validator
from sqlalchemy.orm import Session

from app.api import e2e  # noqa: F401  Register the project count provider required by create_project.
from app.api.preparation import PreparationCreate
from app.api.routes import ProjectIn, create_project
from app.casegen import functional
from app.core.audit import record
from app.core.project_assets import validate_project_ref
from app.ingest.service import add_review_snapshot
from app.models import Clarification, Project, Requirement, TestCase, TestPoint
from app.reports.worksheet import _Fields
from app.requirement import preparation_store, service
from app.requirement.chunker import chunk_document
from app.requirement.extractor import ExtractedEvidence, ExtractedRequirement, ExtractedRule
from app.requirement.semantic_review import classify_clauses, quote_preserves_scope
from app.testpoint import requirement_rules

_Line = Annotated[str, Field(min_length=4, max_length=500), AfterValidator(_Fields.safe_text)]


def _unique(values):
    names = {re.sub(r"\s+", " ", unicodedata.normalize("NFKC", v).casefold()).strip() for v in values}
    if len(values) != len(names):
        raise ValueError("请区分重复的标题、原文或用例")


class Proposal(_Fields):
    name: str = Field(min_length=6, max_length=140)
    kind: Literal["positive", "negative", "boundary", "state_transition", "permission", "idempotency", "recovery"]
    priority: Literal["P0", "P1", "P2", "P3"] = "P1"
    precondition: _Line
    data: str = Field(min_length=2, max_length=400)
    steps: list[_Line] = Field(min_length=2, max_length=12)
    expected: _Line
    question: str = Field(default="", max_length=350)

    def scenario(self):
        return {
            "label": ("待确认 · " if self.question else "") + self.name,
            "expected": self.expected + (f"\n仅作风险假设。{self.question}" if self.question else ""),
        }

    def candidate(self, rule):
        return functional.FunctionalCase(
            title=self.scenario()["label"], scenario_type=self.kind, priority=self.priority,
            preconditions=[self.precondition], steps=self.steps, test_data={"模拟数据": self.data},
            expected_result=self.expected, covered_rules=[rule], needs_confirmation=bool(self.question),
            confirmation_notes=[self.question] if self.question else [],
        )


class Story(_Fields):
    title: str = Field(min_length=4, max_length=140)
    intent: str = Field(default="", max_length=200)
    priority: Literal["P0", "P1", "P2", "P3"] = "P2"
    module: str = Field(min_length=2, max_length=64)
    source: str = Field(min_length=3, max_length=160)
    text: str = Field(min_length=6, max_length=6000)
    rule_name: str = Field(min_length=3, max_length=140)
    quote: str = Field(min_length=6, max_length=1200)
    questions: list[_Line] = Field(min_length=1, max_length=15)
    preparation: str = Field(min_length=4, max_length=800)
    cleanup: str = Field(min_length=4, max_length=900)
    checks: str = Field(min_length=4, max_length=3000)
    cases: list[Proposal] = Field(min_length=1, max_length=12)

    @model_validator(mode="after")
    def scoped(self):
        _unique([c.name for c in self.cases])
        _unique(self.questions)
        if (self.quote not in self.text.splitlines() or not quote_preserves_scope(self.text, self.quote)
                or {c["kind"] for c in classify_clauses(self.quote)} != {"target"}):
            raise ValueError("请提供可独立核对、在原文唯一出现的整行目标要求")
        return self

    def preparation_input(self, pid):
        return PreparationCreate(
            project_id=pid, text=self.text, title=self.title,
            sheet={
                "questions": [{"question": q} for q in self.questions],
                "scenarios": [case.scenario() for case in self.cases],
                "preparation": f"依据《{self.source}》\n{self.preparation}",
                "checks": self.checks, "cleanup": self.cleanup,
            },
        )


class Delivery(_Fields):
    project: str = Field(min_length=2, max_length=120)
    stories: list[Story] = Field(min_length=1, max_length=20)

    @model_validator(mode="after")
    def distinct(self):
        _unique([s.title for s in self.stories])
        _unique([s.text for s in self.stories])
        return self


def _submit(db, pid, story):
    payload = story.preparation_input(pid)
    doc, version = add_review_snapshot(db, pid, payload.title, payload.text)
    chunks = chunk_document(version.parsed, doc.doc_type)
    if len(chunks) != 1 or story.quote not in chunks[0].text:
        raise ValueError("短需求应当在同一原文片段内可核对")
    evidence = ExtractedEvidence(quote=story.quote, section=story.source)
    extracted = ExtractedRequirement(
        module_name=story.module, title=story.title, description=story.text, reasoning_type="explicit",
        evidence=[evidence], clarifications=story.questions, priority=story.priority,
        rules=[ExtractedRule(name=story.rule_name, description=story.quote, evidence=[evidence])],
    )
    stats = dict.fromkeys(("requirements_inserted", "rules", "evidence", "clarifications", "needs_review"), 0)
    service._persist_requirement(db, doc, version, chunks[0], extracted, stats)
    if stats["needs_review"] or not stats.get("rule_evidence"):
        raise ValueError("需求或规则原文无法验证")
    req = db.get(Requirement, stats["_touched_requirement_ids"][0])
    identity = preparation_store._digest(pid, "new", None, None, payload.text)
    info = preparation_store._snapshot_info(payload, identity, None, version)
    intro = f"编码助手送审 · {story.source}。场景与数据为测试设计，待确认项请先与业务核对。"
    info["source_section"] = story.source
    info["notice"] = intro + info.get("notice", "")
    if story.intent:
        info["user_story"] = story.intent
    tasks = [Clarification(requirement_id=req.id, question=q, reason="编码助手送审，等待业务确认")
             for q in story.questions]
    db.add_all(tasks)
    db.flush()
    info["question_links"] = [{"id": t.id, "question": t.question} for t in tasks]
    req.meta = {**req.meta, "preparation": info, "prompt_version": "assistant-v1"}
    requirement_rules.regenerate_for_requirement(db, req.id, use_llm=False)
    points = db.query(TestPoint).filter_by(project_id=pid, requirement_id=req.id).all()
    linked = [p for p in points if len(p.rule_refs or []) == 1 and p.rule_refs[0].get("name") == story.rule_name]
    if len(linked) != 1:
        raise ValueError("原文未生成唯一关联的规则测试点，请核对限制与前提")
    point = linked[0]
    result = functional.FunctionalCaseResult(cases=[c.candidate(story.rule_name) for c in story.cases])
    generated = functional.generate_cases_for_points(db, [point.id], assistant_results={point.id: result})
    if (generated["failed"] or generated["skipped_by_status"] or generated["inserted"] != len(result.cases)):
        raise ValueError("用例未能完整通过上游及写入检查，请核对原文、规则和场景")
    cases = db.query(TestCase).filter_by(project_id=pid, requirement_id=req.id).order_by(TestCase.id).all()
    if len(cases) != len(story.cases) or any(not c.evidence or c.status != "needs_review" for c in cases):
        raise ValueError("送审稿的依据或复核状态不完整")
    # Native evidence-backed drafts are submitted together for review. This
    # operation never clears needs_review, approves or edits an existing asset.
    req.review_status = "needs_review"
    for p in points:
        p.review_status = "needs_review"
        p.review_reason = p.review_reason or "assistant_delivery"
    record(db, target_type="requirement", target_id=req.id, action="create",
           reviewer="coding_assistant", reason="提交原文、设计与功能用例，等待人工核对",
           after={"document_version_id": version.id, "source": story.source, "review_status": req.review_status,
                  "revision": 1, "sheet": info["sheet"], "point_ids": [p.id for p in points],
                  "case_ids": [c.id for c in cases]})
    db.flush()
    return {"id": req.id, "points": len(points), "cases": len(cases),
            "to_check": sum(bool(c.quality_issues) for c in cases)}


def deliver(engine, pack: Delivery, *, write: bool = False):
    """One SQLite transaction even across the existing services' session commits."""
    if engine.dialect.name != "sqlite":
        raise ValueError("仅支持本机 SQLite")
    with engine.connect() as conn:
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        with Session(bind=conn, join_transaction_mode="rollback_only", expire_on_commit=False, autoflush=False) as db:
            if db.query(Project).filter_by(name=pack.project).first():
                raise ValueError("项目已存在，请回平台核对原有草稿")
            project = create_project(ProjectIn(
                name=pack.project,
                description="编码助手按脱敏材料送审。请在 AI 需求分析中打开准备单，点用例数量查看操作与预期。"
                            "场景优先级为测试建议，未操作真实业务，未作人工审批。",
            ), db)
            validate_project_ref(db, project.id)
            rows = []
            for i, story in enumerate(pack.stories, start=1):
                try:
                    rows.append(_submit(db, project.id, story))
                except ValidationError as error:
                    # The underlying error may contain the unredacted input.
                    raise ValueError(f"第 {i} 条格式或长度不符合要求，整批未写入。") from error
                except ValueError as error:
                    raise ValueError(f"第 {i} 条未能送审，整批未写入。{error}") from error
            db.commit()
        if write:
            conn.commit()
        else:
            conn.rollback()
    return {"project_id": project.id if write else None, "stories": len(rows), "written": write,
            **{k: sum(r[k] for r in rows) for k in ("points", "cases", "to_check")},
            "requirements": [r["id"] for r in rows] if write else []}


def _distinct_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("文件中存在重复字段，请核实后再试")
        result[key] = value
    return result


def main():
    parser = argparse.ArgumentParser(description="预检编码助手的脱敏设计。仅可向新项目整批送审。")
    parser.add_argument("file", type=Path)
    parser.add_argument("--write", metavar="SHA256", help="传入预检时的文件摘要，确认写入新项目")
    args = parser.parse_args()
    from app.core.db import engine
    try:
        with args.file.open("rb") as stream:
            raw = stream.read(1_000_001)
        if len(raw) > 1_000_000:
            parser.error("文件过大，请拆分为更短的需求")
        digest = hashlib.sha256(raw).hexdigest()
        if args.write is not None and args.write != digest:
            parser.error("交付文件已变动，请重新预检")
        pack = Delivery.model_validate(json.loads(raw, object_pairs_hook=_distinct_keys))
        result = deliver(engine, pack, write=args.write is not None)
    except (json.JSONDecodeError, UnicodeError):
        parser.error("请提供格式正确的 JSON 文件")
    except ValidationError as exc:
        parser.error(f"请核对输入的格式、范围及脱敏情况。共有 {exc.error_count()} 处问题。")
    except ValueError as exc:
        parser.error(str(exc))
    except Exception:
        parser.error("未能完成送审，请检查数据库、项目和材料后重试")
    print(json.dumps({"sha256": digest, **result}, ensure_ascii=False))


if __name__ == "__main__":
    main()
