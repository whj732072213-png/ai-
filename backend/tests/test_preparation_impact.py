"""112. 答复是笔记，影响是预演；采纳必须精确到当前项目、问题、版本和人选条目。"""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy

import pytest

from app.models import (
    BusinessRule, Clarification, Document, DocumentVersion, Execution, Project, Requirement,
    ReviewRecord, TestCase, TestCaseVersion, TestPoint,
)
from app.requirement.assistant import Delivery, deliver
from tests.test_assistant_delivery import PACK, RULE
from tests.test_preparation import API, api, edit, preview, read, save

ANSWER = "第二次手动同步不重置周期，下一轮仍按首次成功时间起算。"
EXPECTED = "重复手动同步后，下一轮自动同步仍在首次成功满一小时触发。"


def answered(client, item, answer=ANSWER):
    payload = edit(item)
    payload["sheet"]["questions"][0]["answer"] = answer
    result = client.put(f"{API}/{item['id']}", json=payload)
    assert result.status_code == 200, result.text
    return result.json()


@pytest.fixture
def submitted(api):
    c, sessions = api
    result = deliver(sessions.kw["bind"], Delivery.model_validate(PACK), write=True)
    rid, pid = result["requirements"][0], result["project_id"]
    d = answered(c, read(c, rid, pid).json())
    return c, sessions, d


def url(d):
    return f"{API}/{d['id']}/impact"


def report(c, d, focus=1):
    result = c.get(url(d), params={"project_id": d["project_id"], "focus": focus})
    assert result.status_code == 200, result.text
    data = result.json()
    assert data["edit_token"] == d["edit_token"]
    return data


def apply(c, d, view, **changes):
    return c.post(url(d), json={"project_id": d["project_id"], "focus": view["focus"], "token": view["token"], **changes})


def proposal(view):
    target = next(x for x in view["rows"] if x.get("case_id") and x["position"] == 1)
    return {"key": target["key"], "action": "edit", "expected": EXPECTED, "write_case": True}


def test_note_preview_and_selected_writes_are_separate(submitted):
    c, sessions, d = submitted
    with sessions() as db:
        initial_audit = db.query(ReviewRecord).count()
        assert db.query(Clarification).one().status == "open"
    view = report(c, d)
    assert view == report(c, d)
    assert view["answer"] == ANSWER and view["clarification"]["status"] == "open"
    assert view["rules"][0]["text"] == RULE and "同步" in view["check"]
    cases = [x for x in view["rows"] if x.get("case_id")]
    assert len(cases) == 2 and cases[0]["position"] == 1 and "同步" in cases[0]["reason"]
    assert "自动" in cases[0]["proposed"] or "起算" in cases[0]["proposed"]
    assert any(x["action"] == "add" for x in view["rows"])
    with sessions() as db:
        assert db.query(ReviewRecord).count() == initial_audit
        assert db.query(TestCaseVersion).count() == 2
    result = apply(c, d, view, rule=ANSWER, check=view["check"], resolve=True, choices=[proposal(view)])
    assert result.status_code == 200, result.text
    new = result.json()
    assert new["revision"] == d["revision"] + 1
    assert new["review_status"] == "needs_review" and new["text"] == d["text"]
    assert new["sheet"]["scenarios"][0]["expected"] == EXPECTED
    assert new["sheet"]["scenarios"][1] == d["sheet"]["scenarios"][1]
    assert new["review_notes"][0]["rule"] == ANSWER and new["review_notes"][0]["current"]
    assert new["review_notes"][0]["check"] == view["check"]
    assert apply(c, d, view, choices=[proposal(view)]).status_code == 409
    with sessions() as db:
        assert db.query(Clarification).one().status == "resolved"
        assert db.query(BusinessRule).one().description == RULE
        case = db.get(TestCase, cases[0]["case_id"])
        assert case.manual_edited and case.version == 2 and case.status == "needs_review"
        assert db.get(TestCase, cases[1]["case_id"]).version == 1
        versions = db.query(TestCaseVersion).filter_by(case_id=case.id).order_by(TestCaseVersion.version).all()
        assert len(versions) == 2 and versions[0].snapshot["expected_result"] == RULE
        assert versions[1].snapshot["expected_result"] == case.expected_result == EXPECTED
        assert db.query(ReviewRecord).count() >= initial_audit + 3
        assert not db.query(Execution).count()
    assert not report(c, new)["rows"][0]["can_edit_case"]
    assert c.patch(f"/api/testcases/{cases[0]['case_id']}", json={"status":"approved"}).status_code == 409
    changed = answered(c, new, "改为第二次手动同步成功后重新起算。")
    assert not changed["review_notes"][0]["current"]
    assert changed["sheet"]["scenarios"][0]["expected"] == EXPECTED


def test_case_edit_is_opt_in_and_does_not_close_task(submitted):
    c, sessions, d = submitted
    view = report(c, d)
    item = proposal(view)
    item.pop("write_case")
    assert apply(c, d, view, choices=[item]).status_code == 200
    with sessions() as db:
        assert db.query(TestCaseVersion).count() == 2
        assert db.query(Clarification).one().status == "open"


@pytest.mark.parametrize("change", ["case", "parent", "document", "archived", "question", "requirement", "rule", "version", "other"])
def test_refresh_before_write_and_rollback(submitted, change):
    c, sessions, d = submitted
    view = report(c, d)
    ident = next(row["case_id"] for row in view["rows"] if row.get("case_id"))
    with sessions() as db:
        case = db.get(TestCase, ident)
        req = db.get(Requirement, d["id"])
        if change == "case":
            case.expected_result = "其他窗口刚保存"
        elif change == "parent":
            db.get(TestPoint, case.test_point_id).stale = True
        elif change == "document":
            db.get(Document, req.document_id).raw = "不同原文"
        elif change == "archived":
            db.get(Project, d["project_id"]).status = "archived"
        elif change == "question":
            db.query(Clarification).one().status = "closed"
        elif change == "requirement":
            req.locked = True
        elif change == "rule":
            db.query(BusinessRule).one().description = "已变更"
        elif change == "other":
            case.project_id = 12
        else:
            db.get(DocumentVersion, d["document_version_id"]).raw = "错版"
        db.commit()
    res = apply(c, d, view, resolve=True, rule=ANSWER, choices=[proposal(view)])
    assert res.status_code in (400, 404, 409, 422), res.text
    with sessions() as db:
        assert db.query(TestCaseVersion).count() == 2
        assert db.get(Requirement, d["id"]).meta["preparation"]["revision"] == d["revision"]
        assert db.query(Clarification).one().status != "resolved"


@pytest.mark.parametrize("flag", ["locked", "approved", "manual_edited", "stale", "rejected", "deleted_at", "api"])
def test_case_protection_cannot_be_bypassed(submitted, flag):
    from datetime import datetime

    c, sessions, d = submitted
    with sessions() as db:
        case = db.query(TestCase).order_by(TestCase.id).first()
        ident = case.id
        if flag in {"approved", "rejected"}:
            case.status = flag
        elif flag == "api":
            case.case_type = "api"
        else:
            setattr(case, flag, datetime.utcnow() if flag == "deleted_at" else True)
        db.commit()
    view = report(c, d)
    target = [x for x in view["rows"] if x.get("case_id") == ident]
    if flag in {"stale", "rejected", "deleted_at", "api"}:
        assert not target
        return
    assert not target[0]["can_edit_case"]
    result = apply(c, d, view, choices=[proposal(view)], resolve=True)
    assert result.status_code == 409
    with sessions() as db:
        assert db.query(TestCaseVersion).count() == 2 and db.query(Clarification).one().status == "open"


def test_no_resolution_on_ambiguous_mapping(submitted):
    c, sessions, d = submitted
    payload = edit(d)
    payload["sheet"]["questions"].append(deepcopy(payload["sheet"]["questions"][0]))
    d = c.put(f"{API}/{d['id']}", json=payload).json()
    view = report(c, d)
    assert not view["clarification"] and view["blocked"]
    assert apply(c, d, view, resolve=True, rule=ANSWER).status_code == 409


@pytest.mark.parametrize("answer", ["暂定 5 分钟，等产品确认。", "待确认", "可以吗？", "不知道", "可能无需同步"])
def test_uncertain_answer_never_becomes_rule(submitted, answer):
    c, sessions, d = submitted
    d = answered(c, d, answer)
    view = report(c, d)
    assert view["blocked"] and not view["rule"]
    assert apply(c, d, view, rule=answer, resolve=True).status_code == 409


def test_standalone_sheet_review_after_reorder(api):
    c, sessions = api
    d = preview(c, "期票兑换后自动核销。", project_id=11)
    d["sheet"]["questions"].reverse()
    d["sheet"]["questions"][0]["answer"] = "同一订单按票分别去重，重复回执只记录一次。"
    d = save(c, d)
    view = report(c, d)
    assert view["question"] == d["sheet"]["questions"][0]["question"]
    assert not view["clarification"] and any("票" in row["reason"] for row in view["rows"])
    addition = next(row for row in view["rows"] if row["action"] == "add")
    choice = dict(key=addition["key"], action="add", expected=addition["proposed"])
    assert apply(c, d, view, choices=[choice], resolve=True).status_code == 409
    res = apply(c, d, view, choices=[choice], rule=view["rule"])
    assert res.status_code == 200, res.text
    assert len(res.json()["sheet"]["scenarios"]) == len(d["sheet"]["scenarios"]) + 1
    with sessions() as db:
        assert not db.query(Clarification).count() and not db.query(TestCase).count()


def test_cross_scope_conflict_bad_input_rollback(submitted):
    c, sessions, d = submitted
    v = report(c, d)
    assert c.get(url(d), params={"project_id":12, "focus":1}).status_code == 404
    assert c.get(url(d), params={"project_id":d["project_id"], "focus":9}).status_code == 409
    response = apply(c, d, v, rule="密码：secret-value")
    assert response.status_code == 422 and "secret-value" not in response.text
    for choices in ([proposal(v), proposal(v)], [proposal(v), {"key": "case:9999", "action": "keep"}]):
        assert apply(c, d, v, choices=choices, resolve=True).status_code in (409,422)
    with sessions() as db:
        assert db.query(TestCaseVersion).count() == 2 and db.query(Clarification).one().status == "open"
    assert read(c, d["id"], d["project_id"]).json()["edit_token"] == d["edit_token"]


def test_double_submit_and_stale_tab(submitted):
    c, sessions, d = submitted
    v = report(c, d)
    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(pool.map(lambda _: apply(c, d, v, choices=[proposal(v)]).status_code, range(2)))
    assert sorted(statuses) == [200, 409]
    with sessions() as db:
        assert db.query(TestCaseVersion).count() == 3


def test_payment_answer_does_not_replace_unrelated_ticket_expectations(api):
    c, sessions = api
    d = preview(c, "期票兑换后自动核销。", project_id=11)
    d["sheet"]["questions"] = [{"question": "兑换成功后至核销完成前，退款应如何处理？", "answer":"未收到核销回执时退款挂起，暂不出款。"}]
    d["sheet"]["scenarios"] = [
        {"label":"甲票兑换成功后自动核销同一张票","expected":"自动核销与兑换的票号一致。"},
        {"label":"核销回执未到时申请退款","expected":"查看退款进度和实际出款。"},
        {"label":"回执重复到达","expected":"成功仅记一次，乙票无错误出款。"},
        {"label":"同订单乙票先收到回执","expected":"回执必须匹配本票。"},
    ]
    d = save(c, d)
    view = report(c, d)
    assert view["rows"][0]["position"] == 2
    assert [r["position"] for r in view["rows"] if r["action"] == "edit"] == [2]
    assert all(not r["proposed"] for r in view["rows"] if r["action"] == "review")


def test_cannot_apply_partial_ambiguous_confirmation(api):
    c, sessions = api
    for i, answer in enumerate(["再看看", "不确定", "暂时按三分钟，待业务定", "先估算一下"]):
        d = preview(c, f"第{i}组票兑换后自动核销。", project_id=11)
        d["sheet"]["questions"][0]["answer"] = answer
        result = report(c, save(c, d))
        assert result["blocked"] and not result["check"]


def test_case_answer_only_scenario_then_case_is_separate(submitted):
    c,sessions,d=submitted
    view=report(c,d)
    choice=proposal(view)
    choice["write_case"]=False
    saved=apply(c,d,view,choices=[choice]).json()
    revised=report(c,saved)
    row=next(x for x in revised["rows"] if x["key"]==choice["key"])
    assert row["can_edit_case"] and row["target_position"]==1
    update={**choice,"write_case":True,"expected":"核实自动同步后相同窗口没有重复发送。"}
    response=apply(c,saved,revised,choices=[update])
    assert response.status_code==200
    assert response.json()["sheet"]["scenarios"][0]["expected"]==update["expected"]
    with sessions() as db:
        assert db.query(TestCaseVersion).count()==3


def test_local_export_answer_does_not_claim_external_recipient(api):
    c,_=api
    draft=preview(c,"保存后导出的人员名单自动同步最新人员信息。",project_id=11)
    draft["sheet"]["questions"][0]={"question":"导出文件何时同步？","answer":"保存后导出文件立即同步最新名单。"}
    view=report(c,save(c,draft))
    assert "文件" in view["check"] and "接收端" not in view["check"]


def test_revised_answer_protects_only_affected_scenario_on_handoff(submitted):
    from tests.test_design_reuse import design, find, WORK
    c, _, d = submitted
    view = report(c, d)
    new = apply(c, d, view, choices=[proposal(view)]).json()
    current = find(c, "preparation", project_id=d["project_id"])[0]
    assert current["items"][0]["expected"] == EXPECTED
    changed = answered(c, new, "上一版答复待重新核对")
    old = changed["sheet"]["scenarios"][0]
    assert old["expected"] == EXPECTED
    g = find(c, "preparation", project_id=d["project_id"])[0]
    first, second = g["items"][:2]
    assert first["expected"] == "" and "答复已变化" in first["blocked"]
    assert second["expected"] == changed["sheet"]["scenarios"][1]["expected"]
    assert second["origin"]["position"] == 2 and "blocked" not in second
    def create(item):
        return c.post(WORK, json=design(project_id=d["project_id"],items=[item]))
    for stale in (current["items"][0], {**old, "origin": first["origin"]}):
        result = create(stale)
        assert result.status_code == 409 and "行为 1" in result.text
    assert create(second).status_code == 200
    assert read(c, d["id"], d["project_id"]).json()["sheet"]["scenarios"][0] == old
