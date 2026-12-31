"""106. A local assistant can submit a set of drafts, never a sign-off."""
from copy import deepcopy

import hashlib
import json
import sys

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.db import Base
from app.models import (
    AiJob, BusinessRule, Clarification, Document, DocumentVersion, Evidence, Execution, GenerationBatch,
    LlmCallLog, Project, Requirement, ReviewRecord, TestCase, TestCaseVersion, TestPoint,
)
from app.requirement import preparation_store
from app.requirement.assistant import Delivery, deliver
from app.casegen import functional
from app.testpoint import requirement_rules

RULE = "开航当天手动同步游客实名制信息至外部系统，后续每小时自动同步一次。"
STORY = {
    "title": "开航日手动触发与逐小时同步",
    "module": "游客服务",
    "source": "运营说明 · 同步",
    "text": RULE,
    "rule_name": "首次手动及后续逐小时同步",
    "quote": RULE,
    "questions": ["第二次手动同步是否重置计时？"],
    "preparation": "隔离时钟和两组虚构乘客。",
    "cleanup": "移除假数据并确认无待发任务。",
    "checks": "按航次对照同步方式与时间。",
    "cases": [
        {"name": "开航日首次手动与逐小时同步", "kind": "positive", "precondition": "时钟在开航当天",
         "steps": ["手动发起本航次同步", "检查接收端记录", "推进本地时钟并检查下次记录"],
         "data": "模拟时钟，航次甲", "expected": RULE},
        {"name": "延迟回执与下一轮定时同步相遇", "kind": "recovery", "precondition": "已发出一批数据",
         "steps": ["将首轮回执延迟至第二轮", "比对接收端批次和最终值"],
         "data": "模拟时钟，航次乙", "expected": "接收端不回退到旧值。",
         "question": "迟到回执的处理规则尚待业务给出。"},
    ],
}
PACK = {"project": "单独送审", "stories": [STORY]}


@pytest.fixture
def db_engine(tmp_path, monkeypatch):
    def offline(*args, **kwargs):
        pytest.fail("no remote model for local delivery")
    monkeypatch.setattr(functional, "call_structured", offline)
    monkeypatch.setattr(requirement_rules, "call_structured", offline)
    engine = create_engine(f"sqlite:///{tmp_path}/delivery.db")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add_all([Project(name="已有"), Project(name="已归档", status="archived")])
        db.commit()
    yield engine
    engine.dispose()


def empty(engine):
    with Session(engine) as db:
        assert db.query(Project).count() == 2
        for model in (Document, DocumentVersion, Requirement, BusinessRule, Evidence, Clarification,
                      ReviewRecord, TestPoint, TestCase, TestCaseVersion, GenerationBatch, Execution, LlmCallLog, AiJob):
            assert db.query(model).count() == 0, model.__name__


def test_dry_run_and_delivery(db_engine):
    pack = Delivery.model_validate(PACK)
    assert deliver(db_engine, pack)["cases"] == 2
    empty(db_engine)
    out = deliver(db_engine, pack, write=True)
    assert out["cases"] == 2 and out["stories"] == 1
    with Session(db_engine) as db:
        pid = out["project_id"]
        r = db.query(Requirement).one()
        assert r.project_id == pid and r.review_status == "needs_review" and not r.locked
        assert r.description == RULE and r.reasoning_type == "explicit"
        assert db.query(Clarification).filter_by(requirement_id=r.id, status="open").count() >= 1
        rows = db.query(TestCase).order_by(TestCase.id).all()
        assert len(rows) == db.query(TestCaseVersion).count() == 2
        assert all(c.status == "needs_review" and not c.locked and c.version == 1 for c in rows)
        assert all(c.evidence[0]["quote"] == RULE and c.requirement_id == r.id for c in rows)
        assert rows[1].reasoning_type == "unknown" and STORY["cases"][1]["question"] in rows[1].quality_issues
        assert {c.review_status for c in db.query(TestPoint)} == {"needs_review"}
        assert not db.query(ReviewRecord).filter(ReviewRecord.action.in_(["approve", "manual_review"])).count()
        assert not db.query(Execution).count() and not db.query(AiJob).count() and not db.query(LlmCallLog).count()
        restored = preparation_store.detail(db, pid, r.id)
        assert not restored["read_only"] and restored["text"] == RULE
        assert len(restored["sheet"]["scenarios"]) == 2 and "待确认" in restored["sheet"]["scenarios"][1]["label"]
        assert STORY["source"] in restored["notice"]
        assert not restored["sheet"]["questions"][0]["answer"]
        assert requirement_rules.regenerate_for_requirement(db, r.id, use_llm=False)["inserted"] == 0
        assert functional.generate_cases_for_points(db, [rows[0].test_point_id], dry_run=True)["skipped_by_status"] == 1
    with pytest.raises(ValueError):
        deliver(db_engine, pack, write=True)
    with Session(db_engine) as db:
        assert db.query(Project).count() == 3 and db.query(Requirement).count() == 1 and db.query(TestCase).count() == 2


@pytest.mark.parametrize("existing", ["已有", "已归档", " 已有 "])
def test_collision_never_reuses_existing_project(db_engine, existing):
    with pytest.raises(ValueError):
        deliver(db_engine, Delivery.model_validate({**PACK, "project": existing}), write=True)
    empty(db_engine)


@pytest.mark.parametrize("change", [
    {"quote": "开航当天每十分钟同步。"},
    {"quote": "后续每小时自动同步一次。"},
    {"text": RULE + "\n" + RULE},
    {"text": "未授权时，" + RULE},
    {"text": "系统仍允许退款，存在风险。", "quote": "系统仍允许退款，存在风险。"},
    {"text": "建议自动退款。", "quote": "建议自动退款。"},
    {"review_status": "approved"}, {"project_id": 1}, {"locked": True},
    {"questions": ["下载 https://invalid.example"]},
    {"cases": [STORY["cases"][0], STORY["cases"][0]]},
    {"cases": [{**STORY["cases"][0], "steps": ["记录原文", "password=bad"]}]},
    {"cases": [{**STORY["cases"][0], "steps": ["记录原文", "打给 13900000000"]}]},
    {"cases": [{**STORY["cases"][0], "covered_rules": ["自造规则"]}]},
    {"cases": [{**STORY["cases"][0], "kind": "automated"}]},
    {"cases": [{**STORY["cases"][0], "steps": []}]},
])
def test_invalid_never_creates_a_project(db_engine, change):
    with pytest.raises(ValueError):
        item = {**deepcopy(STORY), **change}
        deliver(db_engine, Delivery.model_validate({**PACK, "stories": [item]}), write=True)
    empty(db_engine)


def test_partial_failure_rolls_back_all_native_commits(db_engine, monkeypatch):
    original = functional.generate_cases_for_points

    def fail(*a, **kw):
        result = original(*a, **kw)
        assert result["inserted"] == 2
        raise RuntimeError("中断送审")
    monkeypatch.setattr(functional, "generate_cases_for_points", fail)
    with pytest.raises(RuntimeError, match="中断送审"):
        deliver(db_engine, Delivery.model_validate(PACK), write=True)
    empty(db_engine)


def test_no_silent_model_fallback_on_missing_answer(db_engine):
    with Session(db_engine) as db, pytest.raises(ValueError):
        functional.generate_cases_for_points(db, [5], assistant_results={})
    empty(db_engine)


def test_sources_are_live_and_same_project(db_engine):
    from app.api.routes import get_requirement, get_testcase, get_testpoint
    obj = Delivery.model_validate({**PACK, "stories": [{**STORY, "intent": "作为计调，我要追到接收记录。"}]})
    deliver(db_engine, obj, write=True)
    with Session(db_engine) as db:
        r, case = db.query(Requirement).one(), db.query(TestCase).order_by(TestCase.id).first()
        point = db.get(TestPoint,case.test_point_id)
        assert get_requirement(r.id,db)["requirement"]["user_story"] == obj.stories[0].intent
        assert get_testpoint(point.id,db)["case_count"] == 2
        assert get_testcase(case.id,db)["requirement_title"] == r.title
        assert get_testcase(case.id,db)["testpoint_title"] == point.title
        assert get_testpoint(point.id,db)["requirement_title"] == r.title
        point.project_id = 1
        db.flush()
        assert get_testcase(case.id,db)["testpoint_title"] == ""
        assert get_testpoint(point.id,db)["requirement_title"] == ""
        assert get_testpoint(point.id,db)["case_count"] == 0
        point.project_id = case.project_id
        r.project_id = 1
        db.flush()
        assert get_testcase(case.id,db)["requirement_title"] == ""
        assert get_testpoint(point.id,db)["requirement_title"] == ""
        from datetime import datetime
        r.project_id = case.project_id
        r.deleted_at = point.deleted_at = datetime.utcnow()
        db.flush()
        assert get_testcase(case.id,db)["requirement_title"] == ""
        assert get_testcase(case.id,db)["testpoint_title"] == ""


def test_distinguish_precision_from_permission():
    from app.requirement.permissions import lacks_permission_outcome
    assert not lacks_permission_outcome("全陪票配置零元时不收取费用。", "价格填 0 表示不收取全陪票费用，最多支持 4 位小数")
    assert lacks_permission_outcome("已经查询到订单金额", "经销商不支持主动发起尾款退款")


def test_ambiguous_and_conflicting_cases_not_silently_verified(db_engine):
    other = {**STORY["cases"][0], "expected": "开航当天手动同步游客实名制信息至外部系统，后续每两小时自动同步一次。"}
    pack = Delivery.model_validate({**PACK,"stories":[{**STORY,"cases":[other]}]})
    deliver(db_engine, pack, write=True)
    with Session(db_engine) as db:
        case = db.query(TestCase).one()
        assert case.status == "needs_review" and case.quality_issues
        assert case.reasoning_type != "explicit"
        assert case.review_reason != "assistant_delivery"
        assert db.query(ReviewRecord).filter_by(action="approve").count()==0


def test_cli_confirms_the_inspected_bytes_only(db_engine, tmp_path, monkeypatch, capsys):
    from app.core import db as database
    from app.requirement.assistant import main
    monkeypatch.setattr(database, "engine", db_engine)
    path = tmp_path / "delivery.json"
    path.write_text(json.dumps(PACK), encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["assistant", str(path)])
    main()
    digest = json.loads(capsys.readouterr().out)["sha256"]
    assert digest == hashlib.sha256(path.read_bytes()).hexdigest()
    empty(db_engine)
    monkeypatch.setattr(sys, "argv", ["assistant", str(path), "--write", digest])
    path.write_bytes(path.read_bytes() + b"\n")
    with pytest.raises(SystemExit):
        main()
    assert "文件已变动" in capsys.readouterr().err
    empty(db_engine)
    monkeypatch.setattr(sys, "argv", ["assistant", str(path), "--write", hashlib.sha256(path.read_bytes()).hexdigest()])
    main()
    result = json.loads(capsys.readouterr().out)
    assert result["written"] and result["cases"] == 2


@pytest.mark.parametrize("raw", [
    b'{"project":"private-value","project":"duplicate"}',
    b'{"project":"password=private-value"}',
    b"\xffprivate-value",
    b"a" * 1_000_001,
])
def test_cli_never_echoes_bad_payloads(db_engine, tmp_path, monkeypatch, capsys, raw):
    from app.core import db as database
    from app.requirement.assistant import main
    monkeypatch.setattr(database, "engine", db_engine)
    path = tmp_path / "delivery.json"
    path.write_bytes(raw)
    monkeypatch.setattr(sys, "argv", ["assistant", str(path), "--write", hashlib.sha256(raw).hexdigest()])
    with pytest.raises(SystemExit) as exit_code:
        main()
    output = capsys.readouterr()
    assert exit_code.value.code == 2 and not output.out and "private-value" not in output.err
    empty(db_engine)


def test_same_name_race_commits_one_complete_batch(db_engine):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    gate = Barrier(2)

    def submit():
        gate.wait(timeout=8)
        try:
            return deliver(db_engine, Delivery.model_validate(PACK), write=True)["written"]
        except ValueError as error:
            assert "项目已存在" in str(error)
            return False
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [pool.submit(submit) for _ in range(2)]
        assert sorted(f.result() for f in results) == [False, True]
    with Session(db_engine) as db:
        assert db.query(Project).count() == 3 and db.query(Requirement).count() == 1
        assert db.query(TestCase).count() == db.query(TestCaseVersion).count() == 2


def test_only_grounded_case_can_pass_after_upstream_review(db_engine):
    from fastapi import HTTPException
    from app.api.routes import (
        ManualReviewIn, manual_review_requirement, manual_review_point, manual_review_case,
    )
    deliver(db_engine, Delivery.model_validate(PACK), write=True)
    with Session(db_engine) as db:
        req = db.query(Requirement).one()
        grounded, hypothesis = db.query(TestCase).order_by(TestCase.id).all()
        item = ManualReviewIn(action="approve", reviewer="test", reason="在隔离库核对原文")
        with pytest.raises(HTTPException) as blocked:
            manual_review_case(grounded.id, item, db)
        assert blocked.value.status_code == 409
        manual_review_requirement(req.id, item, db)
        assert preparation_store.detail(db, req.project_id, req.id)["read_only"]
        manual_review_point(grounded.test_point_id, item, db)
        manual_review_case(grounded.id, item, db)
        assert grounded.status == "approved" and grounded.locked
        with pytest.raises(HTTPException) as blocked:
            manual_review_case(hypothesis.id, item, db)
        assert blocked.value.status_code == 409
        assert hypothesis.status == "needs_review" and not hypothesis.locked


def test_preparation_answer_never_changes_the_formal_decision(db_engine):
    from app.api.preparation import PreparationEdit
    from app.api.routes import get_requirement, get_testcase
    result = deliver(db_engine, Delivery.model_validate(PACK), write=True)
    with Session(db_engine) as db:
        rid = result["requirements"][0]
        pid = result["project_id"]
        detail = preparation_store.detail(db, pid, rid)
        assert detail["tracked_questions"]
        q = detail["sheet"]["questions"][0]
        question = q["question"]
        q["answer"] = "由产品在隔离演练中记录，待二次确认。"

        def save(draft):
            return preparation_store.update(db, rid, PreparationEdit(
                project_id=pid, edit_token=draft["edit_token"], title=draft["title"], sheet=draft["sheet"]))
        detail = save(detail)
        row, = get_requirement(rid, db)["clarifications"]
        assert row["preparation_answer"] == q["answer"] and row["status"] == "open"
        assert get_requirement(rid, db)["requirement"]["preparation_questions"]["items"] == []
        assert db.get(Requirement, rid).review_status == "needs_review"
        original = db.get(Clarification, row["id"])
        original.status = "resolved"
        extra = Clarification(requirement_id=rid, question=question)
        db.add(extra)
        db.commit()
        rows = {r["id"]: r for r in get_requirement(rid, db)["clarifications"]}
        assert rows[original.id]["status"] == "resolved" and rows[original.id]["preparation_answer"] == q["answer"]
        assert "preparation_answer" not in rows[extra.id]
        detail = preparation_store.detail(db, pid, rid)
        detail["sheet"]["questions"].append({"question": question, "answer": "同名问题的不同答复"})
        detail = save(detail)
        assert all("preparation_answer" not in r for r in get_requirement(rid, db)["clarifications"])
        assert get_requirement(rid, db)["requirement"]["preparation_questions"]["items"] == detail["sheet"]["questions"]
        detail["sheet"]["questions"] = [{"question": "不同的业务问题？", "answer": "不得挂在原问题上。"}]
        save(detail)
        assert all("preparation_answer" not in r for r in get_requirement(rid, db)["clarifications"])
        assert get_requirement(rid, db)["requirement"]["preparation_questions"]["items"] == detail["sheet"]["questions"]
        assert original.status == "resolved" and extra.status == "open"
        first, second = db.query(TestCase).order_by(TestCase.id).all()
        assert "review_question" not in get_testcase(first.id, db)
        assert get_testcase(second.id, db)["review_question"] == STORY["cases"][1]["question"]
        assert second.expected_result == STORY["cases"][1]["expected"] and second.status == "needs_review"

def test_review_link_is_only_for_the_current_blocking_requirement(db_engine):
    from app.api.routes import list_testcases, list_testpoints

    deliver(db_engine, Delivery.model_validate(PACK), write=True)
    with Session(db_engine) as db:
        req = db.query(Requirement).one()
        case = db.query(TestCase).order_by(TestCase.id).first()
        point = db.get(TestPoint, case.test_point_id)
        doc = db.get(Document, req.document_id)
        key = "approval_requirement_document_id"
        audit = db.query(ReviewRecord.__table__).order_by(ReviewRecord.id).all()
        assert [entry.action for entry in audit] == ["create"]

        def row(read, item, hints=True):
            result = read(db=db, ids=str(item.id), project_id=req.project_id, include_reviewability=hints)
            assert result["total"] == 1 and result["items"][0]["id"] == item.id
            assert not db.dirty
            return result["items"][0]

        for read, item in ((list_testcases, case), (list_testpoints, point)):
            assert key not in row(read, item, False)
            assert row(read, item)[key] == doc.id
        for target, field, value in ((point, "stale", True), (point, "review_status", "rejected"),
                                     (point, "project_id", 1), (doc, "version", doc.version + 1),
                                     (req, "stale", True), (req, "project_id", 1)):
            setattr(target, field, value)
            db.flush()
            # A source can still be pending when a *different* prerequisite blocks review.
            data = list_testcases(db=db, ids=str(case.id), include_reviewability=True)["items"][0]
            assert data["approval_blocker"] and data[key] is None
            db.rollback()
        req.review_status = "approved"
        db.flush()
        assert row(list_testcases, case)["approval_blocker"]  # Pending point, same upstream code.
        assert row(list_testcases, case)[key] is None
        assert not row(list_testpoints, point).get(key)
        db.rollback()
        assert row(list_testcases, case)[key] == doc.id
        assert db.query(ReviewRecord.__table__).order_by(ReviewRecord.id).all() == audit


def test_explain_each_review_prerequisite_without_implying_a_source_change(db_engine):
    from app.api.routes import (get_testpoint, get_testcase, ManualReviewIn,
                                manual_review_requirement, manual_review_point)
    deliver(db_engine, Delivery.model_validate(PACK), write=True)
    with Session(db_engine) as db:
        req = db.query(Requirement).one()
        grounded, risk = db.query(TestCase).order_by(TestCase.id).all()
        point = db.get(TestPoint, grounded.test_point_id)
        stored = deepcopy(point.extra)
        for data in (get_testpoint(point.id, db), get_testcase(grounded.id, db), get_testcase(risk.id, db)):
            assert "来源需求待复核" in data["approval_blocker"]
            assert "已变化" not in str(data)
        check = get_testpoint(point.id, db)["semantic_review"]["checks"][0]
        assert not check["eligible"] and check["findings"][0]["code"] == "UPSTREAM_REVIEW"
        assert point.extra == stored and not db.dirty
        item = ManualReviewIn(action="approve", reviewer="test", reason="隔离演练")
        manual_review_requirement(req.id, item, db)
        assert not get_testpoint(point.id, db).get("approval_blocker")
        assert get_testpoint(point.id, db)["semantic_review"]["checks"][0]["eligible"]
        assert "来源测试点待复核" in get_testcase(grounded.id, db)["approval_blocker"]
        manual_review_point(point.id, item, db)
        assert not get_testcase(grounded.id, db).get("approval_blocker")
        assert get_testcase(risk.id, db)["approval_blocker"]
        assert get_testcase(risk.id, db)["review_question"] == STORY["cases"][1]["question"]
        point.expected_behavior = "与原意不一致"
        db.flush()
        check = get_testpoint(point.id, db)["semantic_review"]["checks"][0]
        assert not check["eligible"] and check["findings"][0]["code"] == "SOURCE_UNVERIFIED"
        assert "核对" in get_testpoint(point.id, db)["approval_blocker"]
        assert "核对" in get_testcase(grounded.id, db)["approval_blocker"]


@pytest.mark.parametrize("state, phrase", [
    ("stale", "已失效"), ("rejected", "已驳回"),
    ("foreign", "不可用"), ("deleted", "不可用"),
])
def test_review_note_hides_unavailable_source_and_never_suggests_approval(db_engine, state, phrase):
    from app.api.routes import get_testpoint, get_testcase
    from datetime import datetime
    deliver(db_engine, Delivery.model_validate(PACK), write=True)
    with Session(db_engine) as db:
        req = db.query(Requirement).one()
        case = db.query(TestCase).order_by(TestCase.id).first()
        if state == "stale":
            req.stale = True
        elif state == "foreign":
            req.project_id = 1
            req.review_status = "rejected"
        elif state == "deleted":
            req.deleted_at = datetime.utcnow()
            req.review_status = "rejected"
        else:
            req.review_status = state
        db.flush()
        for data in (get_testpoint(case.test_point_id, db), get_testcase(case.id, db)):
            assert phrase in data["approval_blocker"]
            if state in ("foreign", "deleted"):
                assert "驳回" not in data["approval_blocker"] and not data.get("requirement_title")


@pytest.mark.parametrize("state, phrase", [
    ("needs_review", "待复核"), ("stale", "已失效"), ("rejected", "已驳回"),
    ("foreign", "不可用"), ("deleted", "不可用"), ("wrong_requirement", "不可用"),
])
def test_case_review_blocker_tracks_only_the_linked_local_point(db_engine, state, phrase):
    from app.api.routes import get_testcase
    from datetime import datetime
    deliver(db_engine, Delivery.model_validate(PACK), write=True)
    with Session(db_engine) as db:
        req = db.query(Requirement).one()
        req.review_status = "approved"
        case = db.query(TestCase).order_by(TestCase.id).first()
        point = db.get(TestPoint, case.test_point_id)
        point.review_status = "rejected"
        if state == "stale":
            point.stale = True
        elif state == "foreign":
            point.project_id = 1
        elif state == "wrong_requirement":
            point.requirement_id = req.id + 10
        elif state == "deleted":
            point.deleted_at = datetime.utcnow()
        else:
            point.review_status = state
        db.flush()
        data = get_testcase(case.id, db)
        assert "来源测试点" + phrase in data["approval_blocker"]
        assert requirement_rules.semantic_approval_blocked(db, case)
        if phrase == "不可用":
            assert "驳回" not in data["approval_blocker"] and not data.get("testpoint_title")
