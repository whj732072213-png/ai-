"""待核原句必须与同次预览使用相同资格判断。原因只用于阅读原文。"""
import json

import pytest

from app.models import Requirement
from app.requirement.preparation import preview_text
from app.requirement.preparation_rules import review_source
from tests.test_preparation import API, api, body, preview, read, save

RULE = "报销金额超过500元时需经理审批，否则无需经理审批"
REQUEST = "外出申请需填写目的地、出发时间和返回时间等"
ASK = "是否可以对同一张单重复审核？"
CONFLICT = "每次最多上传 2 个附件，超出时禁止上传。\n每次最多上传 4 个附件，超出时禁止上传。"


def checked(raw):
    draft = preview_text(raw, False, with_actions=True)
    analysis = draft["analysis"]
    view = draft["action_preview"]
    source = review_source(raw)
    refs = view.get("pending_sources", [])
    assert len(refs) == view["pending"] == len(source.pending)
    assert len(source.eligible) == view["eligible"]
    assert all(set(item) == {"section", "index", "reason"} for item in refs)
    assert len({(r["section"], r["index"]) for r in refs}) == len(refs)
    assert [analysis[r["section"]][r["index"]] for r in refs] == source.pending
    assert not set(source.pending).intersection(row["basis"] for row in view["rows"])
    return refs, view


@pytest.mark.parametrize(("raw", "reason"), [
    (REQUEST, "target"),
    (ASK, "clarify"),
    (CONFLICT, "conflict"),
    (RULE + "。\n" + RULE, "scope"),
    ("本次要求：必须保存。", "length"),
])
def test_hold_reasons_come_from_the_actual_review(raw, reason):
    refs, view = checked(raw)
    assert refs and {r["reason"] for r in refs} == {reason}
    assert not view["eligible"] and not view["rows"] and not view["gaps"]


def test_preserve_sections_with_interleaved_excluded_and_eligible_lines():
    raw = "\n".join(["背景：此前沿用旧版。", RULE + "。", REQUEST + "。", ASK, CONFLICT, "本次不做：关闭接口。"])
    refs, panel = checked(raw)
    assert panel["planned"] == 3 and panel["eligible"] == 1
    assert {e["basis"] for e in panel["rows"]} == {RULE}
    assert [ref["reason"] for ref in refs].count("conflict") == 2
    assert {"section": "rules", "index": 1, "reason": "target"} in refs
    assert all(ref["section"] in ("unclear", "rules") for ref in refs)


def test_only_preview_has_machine_explanation(api):
    c, sessions = api
    d = preview(c, REQUEST, project_id=11)
    assert d["action_preview"]["pending_sources"] == [{"section": "rules", "index": 0, "reason": "target"}]
    forged = body(d)
    forged["action_preview"] = {"pending_sources": []}
    assert c.post(API, json=forged).status_code == 422
    saved = save(c, d)
    assert saved["sheet"] == d["sheet"] == read(c, saved["id"]).json()["sheet"]
    with sessions() as db:
        assert "pending_sources" not in str(db.get(Requirement, saved["id"]).meta)
    assert "pending_sources" not in str(read(c, saved["id"]).json())


def test_complete_line_list_without_repeating_original_payload():
    raw = "\n".join(f"第{i}组是否需要进一步确认？" for i in range(300))
    refs, panel = checked(raw)
    assert len(refs) == 300 and not panel["truncated"]
    assert "进一步确认" not in json.dumps(panel, ensure_ascii=False)
    assert "pending_sources" not in checked(RULE)[1]
