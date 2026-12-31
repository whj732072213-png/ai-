"""Long requirements stay auditable when the worksheet has a 50-item limit."""
from types import SimpleNamespace
import pytest

from app.models import Execution, Requirement, ReviewWorksheet, TestCase, TestPoint
from app.reports.designs import _case_expectation
from tests.test_design_depth import approve_all
from tests.test_design_guidance import TICKET_TEXT, prepare, progress
from tests.test_design_reuse import WORK, design
from tests.test_preparation import api


ROLES = "会员 游客 用户 代理 员工 经理 主管 店长 司机 顾客 商家 销售 客服 财务 会计 管理员 审核员 采购 运营".split()
LONG = "\n".join(f"{role}支付成功后{i * 5}分钟内可以申请退款。" for i, role in enumerate(ROLES, 1))


def test_complete_stable_batches_including_a_selected_case_on_the_last_page(api):
    c, sessions = api
    rid, pids, cids = prepare(api, LONG)
    assert len(cids) == 57
    approve_all(c, pids, cids[1:])
    selected = max(cids)
    query = dict(case_id=selected, collect=True)
    assert "50" in progress(c, rid, 409, **query)["detail"]  # legacy path never truncates
    first = progress(c, rid, batch_no=1, **query)
    assert first["item"]["origin"]["id"] == selected
    a = first["bundle"]
    assert (a["total"], a["pages"], a["excluded"], a["start"], a["end"]) == (56, 2, 1, 1, 50)
    assert len(a["snapshot"]) == 64 and len(a["items"]) == 50
    assert "重新" in progress(c, rid, 409, batch_no=2, **query)["detail"]
    snap = dict(batch_no=2, batch_snapshot=a["snapshot"])
    b = progress(c, rid, **query, **snap)["bundle"]
    assert (b["number"], b["total"], b["excluded"], b["start"], b["end"]) == (2, 56, 1, 51, 56)
    assert b["snapshot"] == a["snapshot"] and len(b["items"]) == 6
    assert b["preparation"] == a["preparation"] and b["cleanup"] == a["cleanup"]
    assert [i["origin"]["id"] for i in a["items"] + b["items"]] == sorted(cids[1:])
    assert b == progress(c, rid, collect=True, case_id=cids[2], **snap)["bundle"]
    progress(c, rid, 409, batch_no=3, batch_snapshot=a["snapshot"], **query)
    with sessions() as db:
        assert db.query(ReviewWorksheet).count() == 0
    # Opening a page does not freeze anything or supply observations.
    def freeze(page, items=None):
        collection = {"requirement_id": rid, "number": page["number"], "snapshot": page["snapshot"]}
        return c.post(WORK, json=design(items=items or page["items"], collection=collection))

    assert freeze(a, b["items"]).status_code == 409
    assert freeze(b, b["items"][1:]).status_code == 409
    for page in (a, b):
        response = freeze(page)
        assert response.status_code == 200, response.text
        assert response.json()["events"] == []
        assert page["snapshot"] not in response.text
        assert all(not item["origin"]["edited"] for item in response.json()["items"])
    with sessions() as db:
        db.get(TestCase, cids[4]).version += 1
        db.commit()
        assert db.query(ReviewWorksheet).count() == 2 and db.query(Execution).count() == 0
    # Changes on a different page invalidate a previously opened set.
    assert "变化" in progress(c, rid, 409, **query, **snap)["detail"]
    assert freeze(b).status_code == 409
    assert c.post(WORK, json=design(items=a["items"])).status_code == 409
    with sessions() as db:
        db.get(TestCase, cids[4]).stale = True
        db.commit()
    progress(c, rid, 409, **query, **snap)
    updated = progress(c, rid, batch_no=1, **query)["bundle"]
    assert updated["snapshot"] != a["snapshot"] and updated["excluded"] == 2


def test_opt_in_batches_keep_the_small_sheet_order_and_reject_invalid_requests(api):
    c, _ = api
    rid, pids, cids = prepare(api, TICKET_TEXT)
    approve_all(c, pids, cids)
    query = dict(case_id=cids[-1], collect=True)
    a = progress(c, rid, batch_no=1, **query)["bundle"]
    assert a["pages"] == a["number"] == a["start"] == 1
    assert a["items"][0]["origin"]["id"] == cids[-1]
    assert a["total"] == a["end"] == len(cids)
    assert a["items"] == progress(c, rid, **query)["bundle"]["items"]
    progress(c, rid, 422, batch_no=0, **query)
    progress(c, rid, 422, batch_no=1)
    progress(c, rid, 422, batch_snapshot=a["snapshot"], **query)
    assert "秘密" not in str(progress(c, rid, 422, batch_snapshot="秘密", batch_no=1, **query))
    progress(c, rid, 409, batch_snapshot="0" * 64, batch_no=1, **query)


def test_batch_query_combinations_are_opt_in_and_validate_before_collection(api):
    c, sessions = api
    rid, pids, cids = prepare(api, TICKET_TEXT)
    approve_all(c, pids, cids)
    assert "bundle" not in progress(c, rid)
    legacy = progress(c, rid, collect=True)["bundle"]
    assert set(legacy) == {"items", "preparation", "cleanup", "excluded"}
    first = progress(c, rid, collect=True, batch_no=1)["bundle"]
    snapshot = first["snapshot"]
    assert first["items"] == legacy["items"]
    assert first == progress(c, rid, collect=True, batch_no=1, batch_snapshot=snapshot)["bundle"]
    for invalid in (-1, 0, 2**31, "1.5", "true"):
        progress(c, rid, 422, collect=True, batch_no=invalid, batch_snapshot=snapshot)
    for invalid in ("", "0" * 63, "a" * 65, "A" * 64, "g" * 64, "f" * 64 + "\n"):
        progress(c, rid, 422, collect=True, batch_no=1, batch_snapshot=invalid)
    for params in (dict(batch_no=1), dict(batch_snapshot=snapshot),
                   dict(collect=False, batch_no=2, batch_snapshot=snapshot),
                   dict(collect=True, batch_snapshot=snapshot)):
        progress(c, rid, 422, **params)
    assert "重新汇总" in progress(c, rid, 409, collect=True, batch_no=2)["detail"]
    assert "超出" in progress(c, rid, 409, collect=True, batch_no=2**31 - 1, batch_snapshot=snapshot)["detail"]
    with sessions() as db:
        assert not db.query(ReviewWorksheet).count() and not db.query(Execution).count()


@pytest.mark.parametrize("field,value", [
    ("preconditions", ["另一个场景"]), ("test_data", {"改动": 1}), ("scenario_type", "unknown")
])
def test_judgment_is_not_copied_onto_data_different_from_the_reviewed_template(api, field, value):
    _, sessions = api
    rid, pids, cids = prepare(api, LONG.splitlines()[0])
    with sessions() as db:
        case = db.get(TestCase, cids[0])
        req, point = db.get(Requirement, rid), db.get(TestPoint, pids[0])
        assert "本项核对" in _case_expectation(case, req, point)
        changed = SimpleNamespace(**{**vars(case), field: value})
        assert _case_expectation(changed, req, point) == case.expected_result
