"""105. 设计复用与按项目的只读建议。"""
import pytest

from app.models import Document, Requirement, ReviewWorksheet, TestCase, TestPoint
from tests.test_preparation import api, preview, TICKET, API

BASE = "/api/reports/"
LIB = BASE + "designs"
WORK = BASE + "worksheets"
ITEM = {"label": "期票兑换后回查", "expected": "同一张票已核销"}


def design(**more):
    return (
        dict(
            project_id=11,
            owner="检查员",
            title="渠道期票",
            environment="隔离",
            build="RC1",
            preparation="设置未核销票",
            cleanup="回查",
            items=[ITEM],
        )
        | more
    )


def save_prep(c):
    r = preview(c, TICKET)
    return c.post(API, json={"text": TICKET, "project_id": 11, "sheet": r["sheet"], "title": r["title"]}).json()


def find(c, kind="worksheet", **more):
    r = c.post(LIB, json=dict(project_id=11, kind=kind) | more)
    assert r.status_code == 200, r.text
    return r.json()["groups"]


def seed(db):
    db.add(Document(id=41, project_id=11, name="订单", doc_type="prd", raw=TICKET, content_hash="example"))
    db.flush()
    db.add(
        Requirement(id=42, project_id=11, document_id=41, review_status="approved", title="期票兑换", description=TICKET)
    )
    db.flush()
    db.add(TestPoint(id=43, project_id=11, requirement_id=42, title="核销记录", review_status="approved"))
    db.flush()
    db.add(
        TestCase(
            id=44,
            project_id=11,
            test_point_id=43,
            requirement_id=42,
            name="兑换后同票回查",
            case_type="functional",
            expected_result="系统核销",
            status="approved",
            test_data={"token": "never-expose-me"},
        )
    )
    db.commit()


def test_reuse_separate_edits_sources_and_events(api):
    c, s = api
    old = c.post(WORK, json=design()).json()
    r = c.post(
        f"{WORK}/{old['id']}/events",
        json=dict(
            project_id=11,
            item_id=1,
            revision=1,
            build="RC1",
            environment="隔离",
            actual="不要带走",
            evidence="P-1",
            reviewer="甲",
            status="failed",
        ),
    )
    assert r.status_code == 200
    rows = find(c, q="期票")
    assert "不要带走" not in str(rows) and "P-1" not in str(rows)
    assert not find(c, q="空") and not find(c, project_id=12)
    assert find(c, q=str(old["id"])) == rows
    item = rows[0]["items"][0]
    assert item["origin"]["revision"] == 2
    for change in [{"id": 2}, {"revision": 1}, {"position": 2}, {"token": "a" * 64}]:
        assert c.post(WORK, json=design(items=[item | {"origin": item["origin"] | change}])).status_code == 409
    assert c.post(WORK, json=design(items=[item], project_id=12)).status_code == 409
    assert c.post(WORK, json=design(items=[item, item | {"label": "改名"}])).status_code == 422
    item["expected"] = "同票一条记录"
    saved = c.post(WORK, json=design(items=[item], build="RC2")).json()
    assert saved["events"] == [] and saved["summary"]["missing"] == 1
    assert saved["items"][0]["origin"] == {
        "kind": "worksheet",
        "id": old["id"],
        "position": 1,
        "revision": 2,
        "edited": True,
    }
    assert saved["items"][0]["expected"] == "同票一条记录"
    with s() as db:
        assert db.get(ReviewWorksheet, old["id"]).items[0]["expected"] == ITEM["expected"]
        assert db.query(ReviewWorksheet).count() == 2


@pytest.mark.parametrize(
    "change", ["stale", "deleted", "secret", "version", "rejected", "edited", "upstream", "foreign"]
)
def test_only_current_approved_case_design(api, change):
    c, s = api
    with s() as db:
        seed(db)
    rows = find(c, "case", q="期票")
    assert rows and "never-expose" not in str(rows)
    item = rows[0]["items"][0]
    assert item["expected"] == "系统核销"
    assert not find(c, "case", project_id=12)
    with s() as db:
        obj = db.get(TestCase, 44)
        if change == "stale":
            obj.stale = True
        if change == "deleted":
            db.delete(obj)
        if change == "secret":
            obj.expected_result = "token=123"
        if change == "version":
            obj.version = 2
        if change == "rejected":
            obj.status = "rejected"
        if change == "edited":
            obj.expected_result = "内容已改"
        if change == "upstream":
            db.get(Requirement, 42).review_status = "needs_review"
        if change == "foreign":
            db.get(TestPoint, 43).project_id = 12
        db.commit()
    if change not in {"version", "edited"}:
        assert not find(c, "case")
    assert c.post(WORK, json=design(items=[item])).status_code == 409
    with s() as db:
        assert db.query(ReviewWorksheet).count() == 0


def test_prep_and_paging(api):
    c, s = api
    draft = save_prep(c)
    group = find(c, "preparation")[0]
    assert group["id"] == draft["id"]
    item = group["items"][0]
    assert c.post(WORK, json=design(items=[item])).status_code == 200
    with s() as db:
        db.get(Requirement, draft["id"]).review_status = "rejected"
        db.commit()
    assert not find(c, "preparation") and c.post(WORK, json=design(items=[item])).status_code == 409
    for n in range(6):
        assert c.post(WORK, json=design(title="第" + str(n))).status_code == 200
    assert len(find(c, page=2)) == 2
    assert c.post(LIB, json={"project_id": 13, "kind": "worksheet"}).status_code == 400
    assert (
        "never-expose-me" not in c.post(LIB, json={"project_id": 11, "kind": "case", "q": "token=never-expose-me"}).text
    )


def test_saved_preparation_respects_native_generation_gate(api, monkeypatch):
    from app.testpoint import requirement_rules

    c, s = api
    text = "开航当天手动同步游客实名制信息至外部系统，后续每小时自动同步一次。"
    p = preview(c, text)
    saved = c.post(API, json={"text": text, "project_id": 11, "sheet": p["sheet"], "title": p["title"]}).json()
    base = f"/api/requirements/{saved['id']}"
    r = c.post(base + "/testpoints/generate", json={"dry_run": True})
    assert r.status_code == 400 and "待复核" in r.text
    with s() as db:
        assert db.query(TestPoint).count() == 0
    assert (
        c.post(
            base + "/manual-review", json={"action": "approve", "reviewer": "隔离测试", "reason": "验证原生审核门禁"}
        ).status_code
        == 200
    )
    monkeypatch.setattr(requirement_rules, "_llm_points", lambda *a, **kw: ([], {"status": "unavailable"}))
    r = c.post(base + "/testpoints/generate", json={"dry_run": True})
    # 115 · 已审的明确原句应有一条可核对的规则。预演仍不能保存测试点。
    assert r.status_code == 200 and r.json()["stats"]["rules_total"] == 1, r.text
    assert not r.json()["stats"]["llm"]["called"]
    with s() as db:
        assert db.query(TestPoint).count() == 0
        result = requirement_rules.regenerate_for_requirement(db, saved["id"], use_llm=False)
        point = db.query(TestPoint).one()
        assert result["inserted"] == 1 and len(point.rule_refs) == 1 and point.rule_refs[0]["explicit"]
        assert point.expected_behavior == point.evidence[0]["quote"] == text.rstrip("。")


def test_direct_handoff_rechecks_saved_draft_before_freeze(api):
    c, s = api
    draft = save_prep(c)
    ref = {
        "kind": "preparation",
        "id": draft["id"],
        "revision": draft["revision"],
        "token": draft["edit_token"],
        "position": 1,
    }
    item = draft["sheet"]["scenarios"][0] | {"origin": ref}
    assert c.post(WORK, json=design(items=[item])).status_code == 200
    with s() as db:
        db.get(Requirement, draft["id"]).title = "来源标题变更"
        db.commit()
    assert c.post(WORK, json=design(items=[item])).status_code == 409
