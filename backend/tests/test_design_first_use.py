"""整份交付走真实准备单接口。敏感字段只点名，演练时现场准备。"""
import json

import pytest

from app.models import TestCase
from app.reports.worksheet import _Fields
from tests.test_design_application_flow import RAW
from tests.test_design_guidance import prepare
from tests.test_preparation import API, api, body, preview, save


@pytest.mark.parametrize("text,manual,synthetic", [
    (RAW, ["姓名"], {"工号": "QA-002", "入职日期": "2026-06-11"}),
    ("学员提交借阅申请，填写学生姓名、电话号码、领取日期，提交后由老师复核。",
     ["学生姓名", "电话号码"], {"领取日期": "2026-06-11"}),
])
def test_synthetic_form_examples_can_be_shared_without_sensitive_assignments(api, text, manual, synthetic):
    client, _ = api
    d = preview(client, text, project_id=11)
    form, = [r for r in d["action_preview"]["rows"] if "填写" in r["data"]]
    _Fields.safe_text(json.dumps(form["data"], ensure_ascii=False))
    assert form["data"]["现场合成"] == manual and form["data"]["演练值"] == synthetic
    assert "现场" in form["setup"] and all(name in form["basis"] for name in manual)
    saved = save(client, d)
    item, = [s for s in saved["sheet"]["scenarios"] if s["label"] == form["title"]]
    assert item["expected"].startswith("演练输入　")
    assert json.loads(item["expected"].splitlines()[0].split("　", 1)[1]) == form["data"]


def test_saved_cases_also_have_a_portable_form_example(api):
    prepare(api, RAW)
    with api[1]() as db:
        form, = [r for r in db.query(TestCase) if "填写" in r.test_data]
        _Fields.safe_text(json.dumps(form.test_data, ensure_ascii=False))
        assert form.test_data["现场合成"] == ["姓名"] and "工号" in form.test_data["演练值"]


@pytest.mark.parametrize("bad", ["姓名：张某", "学生姓名 = 示例甲", "手机号：13800000000", '演练输入　{"填写":{"姓名":"我是虚构的"}}'])
def test_never_rewrite_submitted_private_inputs(api,bad):
    client,_ = api
    d = preview(client, RAW, project_id=11)
    data = body(d)
    data["sheet"]["scenarios"][0]["expected"] = bad
    assert client.post(API, json=data).status_code == 422
    assert client.post(API+"/preview", json={"text": RAW+"\n"+bad}).status_code == 422
