"""113. 本机样本按来源和批次归属。测试读写只走临时库。"""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime
from uuid import uuid4

from alembic import command
import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker

from app.core import project_assets
from app.core.config import settings
from app.core.db import _alembic_config
from app.models import Document, Execution, Project, Requirement, ReviewRecord, TestCase
from tests.test_preparation import api, edit, preview, read, save, API, HR, TICKET

BASE = "/api/fixtures"
PART = "针对订单内单张船票 / 单个床位的退订申请（如同行 4 人中 1 人临时取消）进行精细审核与库存释放。"
CHANGE = "订单可进行改签（补差价不退款）"
MODIFY = "如执行「修改游客」，订单须处于开航前（未登船）且未取消状态，建议在海事报备前完成实名补录。"


def source(c, material=PART, pid=11):
    return save(c, preview(c, material, project_id=pid))


def payload(d, **kw):
    return {
        "preparation_id": d["id"],
        "project_id": d["project_id"],
        "edit_token": d["edit_token"],
        "request_id": uuid4().hex,
        **kw,
    }


def result(r):
    assert r.status_code == 200, r.text[:500]
    return r.json()


def start(c, d, **kw):
    return result(c.post(BASE, json=payload(d, **kw)))


def get(c, b):
    return result(c.get(f"{BASE}/{b['id']}", params={"project_id": b["project_id"]}))


def act(c, b, action, **kw):
    args = {k: b[k] for k in ("project_id", "revision", "token")}
    return c.post(f"{BASE}/{b['id']}/actions", json={**args, "action": action, **kw})


def dataset(c, b):
    return c.get(f"{BASE}/{b['id']}/data", params={"project_id": b["project_id"], "revision": b["revision"]})


@pytest.mark.parametrize(
    "material,recipe,terms",
    [
        ("尾款不支持经销商主动退款", "refund_rights", ["尾款", "定金", "经销商", "未出款"]),
        ("定金超时未完成下单扣除阶梯违约金", "overdue", ["早一秒", "等值", "晚一秒", "已完成"]),
        ("按航次维度自动汇总定金总额，一目了然掌握各航次定金沉淀情况。", "aggregate", ["甲", "乙", "40.00"]),
        ("在订单行操作列可发起改房型释放基础库存或升舱对调操作，系统自动更新库存占用并留存记录。", "swap", ["原房型", "目标房型", "对照"]),
        ("价格填 0 表示不收取全陪票费用，最多支持 4 位小数", "precision", ["0.0001", "0.00001", "待核对"]),
        (
            "切换 「待接站」 / 「已核销」 / 「全部游客」 标签，找到对应游客行点击操作列 「核销」，系统自动记录核销时间与现场经办人。",
            "attendance",
            ["同名", "现场", "已核销"],
        ),
        ("仅状态为 「待审批」 的申请单才显示操作列 「审批」 按钮（已通过/已驳回单据仅可查看详情）。", "approval", ["待审批", "已驳回", "已通过", "仅查看"]),
        ("根据所选分销商带入签约价格、可用授信与余额。", "distributor", ["甲", "乙", "签约"]),
        (PART, "partial_4", ["待审核", "未退", "对照", "已释放"]),
        (TICKET, "ticket", ["已兑换", "未核销", "未兑换", "已核销"]),
        (CHANGE, "rebook", ["99.99", "100.00", "100.01", "补差"]),
        (MODIFY, "guest", ["未开航", "已取消", "已开航", "已补全"]),
        ("用户下单后，系统生成订单，C端付全款、B端先付定金", "payment", ["定金", "全款", "尾款"]),
        ("市场退票审批通过，需释放原库存池的库存。", "partial", ["已释放", "未退"]),
        ("多个库存池合计不能超过物理房量。", "capacity", ["上限", "可用", "提交"]),
        ("配置公共库存池，独立配额的总和不得超配。", "capacity", ["上限", "可用", "提交"]),
        (HR, "onboard", ["同日", "前一天", "后一天", "待登记"]),
        ("开航当天手动同步游客实名制信息至外部系统，后续每小时自动同步一次。", "sync", ["手动", "整点", "一小时"]),
        ("订单允许发起尾款退款。", "payment", ["定金", "全款", "尾款"]),
        ("航次被征用时需批量转换订单，取消旧订单、生成新订单。", "transfer", ["原单", "新单", "归属"]),
    ],
)
def test_templates_readback_and_cleanup(api, material, recipe, terms):
    c, sessions = api
    d = source(c, material)
    b = start(c, d)
    assert b["recipe"] == recipe and b["status"] == "ready" and not b["reused"]
    assert b["revision"] == 1 and b["source_current"] and b["verified"] and b["token"]
    assert b["count"] == len(b["rows"]) >= 3
    assert len({x["id"] for x in b["rows"]}) == b["count"]
    assert all(r["id"].startswith(f"LAB-{b['id']}-") for r in b["rows"])
    download = result(dataset(c, b))
    assert download["rows"] == b["rows"] and download["schema"] == "atp-fixtures/v1"
    assert all(k not in str(download) for k in [d["text"], "edit_token", "request_id", "token", "http://"])
    exercised = result(act(c, b, "exercise"))
    assert exercised["status"] == "changed" and exercised["rows"] != b["rows"]
    assert all(word in str(b["rows"] + exercised["rows"]) + exercised["action_label"] for word in terms)
    assert b["rows"][-1] == exercised["rows"][-1]
    assert dataset(c, b).status_code == 409
    replay = result(act(c, exercised, "exercise"))
    assert replay["rows"] == exercised["rows"] and replay["events"][-1]["action"] == "replay"
    restored = result(act(c, replay, "restore"))
    assert restored["rows"] == b["rows"] and restored["status"] == "ready"
    cleaned = result(act(c, restored, "cleanup"))
    assert cleaned["status"] == "cleaned" and cleaned["rows"] == [] and cleaned["count"] == 0
    assert cleaned["events"][-1]["remaining"] == 0
    assert dataset(c, cleaned).status_code == 409 and act(c, cleaned, "restore").status_code == 409
    assert get(c, b)["status"] == "cleaned"
    assert read(c, d["id"]).json()["edit_token"] == d["edit_token"]
    with sessions() as db:
        assert not db.query(Execution).count() and not db.query(TestCase).count()
        assert db.query(ReviewRecord).filter_by(target_type="fixture", target_id=b["id"]).count() == 5
        assert db.get(Requirement, d["id"]).review_status == "needs_review"


def test_interrupt_close_reopen_retry_cleanup_and_restore_new(api):
    c, sessions = api
    d = source(c)
    request = payload(d)
    first = result(c.post(BASE, json=request))
    failed = result(act(c, first, "interrupt"))
    assert failed["status"] == "interrupted" and failed["rows"] != first["rows"]
    assert failed["rows"][-1] == first["rows"][-1]
    assert dataset(c, failed).status_code == 409
    assert act(c, failed, "exercise").status_code == 409
    again = start(c, d)
    assert again["reused"] and again["id"] == first["id"] and again["status"] == "interrupted"
    history = result(c.get(BASE, params={"project_id": 0, "active": True}))
    assert history["total"] == history["live"] == 1 and history["items"][0]["status"] == "interrupted"
    assert result(c.get(BASE, params={"project_id": 12}))["total"] == 0
    assert result(c.get(BASE, params={"project_id": -1}))["total"] == 0
    recovered = result(act(c, again, "exercise_clean"))
    assert recovered["status"] == "cleaned"
    assert [ev["action"] for ev in recovered["events"]] == [
        "prepare",
        "interrupt",
        "restore",
        "exercise",
        "cleanup",
    ]
    assert [ev["remaining"] for ev in recovered["events"]] == [first["count"]] * 4 + [0]
    assert get(c, first)["events"] == recovered["events"]
    assert result(c.get(BASE, params={"project_id": 11, "active": True}))["total"] == 0
    retry = result(c.post(BASE, json=request))
    assert retry["id"] == first["id"] and retry["status"] == "cleaned" and retry["reused"]
    other = start(c, d)
    assert other["id"] != first["id"] and other["rows"] != first["rows"]
    assert act(c, first, "cleanup").status_code == 409
    assert get(c, other)["count"] == other["count"]


def test_auto_mode_one_click_validates_and_cleans_without_live_data(api):
    c, _ = api
    d = source(c, TICKET)
    b = start(c, d, exercise_clean=True)
    assert b["status"] == "cleaned" and b["count"] == 0
    assert [ev["action"] for ev in b["events"]] == ["prepare", "exercise", "cleanup"]
    assert [ev["remaining"] for ev in b["events"]][-1] == 0


@pytest.mark.parametrize(
    "material",
    [
        "请优化界面。",
        "订单列表只展示定金与尾款。",
        "定金规则不变。",
        "只需要更改尾款字段名。",
        "禁止分销商代录，不能带入签约价格、授信与余额。",
        "暂不执行升舱或换房，不更新库存。",
        "禁止在列表展示待审批状态按钮。",
        "本次不调整定金超时违约金规则。",
        "仅将按钮名改为“改签补差价不退款”。",
        "旧系统允许核销船票。",
        "【暂不实现】\n退票释放库存。",
        "下期考虑同步实名制信息至外部系统。",
        "导出名单文件时自动同步最新游客信息。",
        "本次不涉及改签补差价不退款。",
    ],
)
def test_insufficient_evidence_requires_template_instead_of_guess(api, material):
    c, _ = api
    d = source(c, material)
    plan = result(c.get(f"{BASE}/plans/{d['id']}", params={"project_id": 11}))
    assert (
        plan["recipe"] is None and not plan["active"] and "ticket" in {opt["key"] for opt in plan["options"]}
    )
    assert c.post(BASE, json=payload(d)).status_code == 422
    assert not result(c.get(BASE, params={"project_id": 11}))["total"]
    assert start(c, d, recipe="ticket")["recipe"] == "ticket"


def test_parallel_create_exclusive_and_concurrent_cleanup(api):
    c, _ = api
    d = source(c)
    with ThreadPoolExecutor(2) as pool:
        rows = list(pool.map(lambda _: start(c, d), range(2)))
    assert rows[0]["id"] == rows[1]["id"] and sum(r["reused"] for r in rows) == 1
    assert c.post(BASE, json=payload(d, exclusive=True)).status_code == 409
    assert c.post(BASE, json=payload(d, exercise_clean=True)).status_code == 409
    assert c.post(BASE, json=payload(d, recipe="ticket")).status_code == 409
    with ThreadPoolExecutor(2) as pool:
        outcomes = list(
            pool.map(lambda action: act(c, rows[0], action).status_code, ["cleanup", "interrupt"])
        )
    assert sorted(outcomes) == [200, 409]
    assert len(get(c, rows[0])["events"]) == 2


@pytest.mark.parametrize(
    "field,value",
    [
        ("project_id", 12),
        ("project_id", True),
        ("project_id", 0),
        ("revision", False),
        ("token", "0" * 64),
        ("action", "drop"),
        ("filter", "所有订单"),
        ("batch", "LAB-1"),
        ("url", "https://private.domain/"),
        ("recipe", "ticket"),
        ("rows", []),
        ("token", "password=do-not-echo"),
    ],
)
def test_no_unscoped_write_or_payload_echo(api, field, value):
    c, _ = api
    b = start(c, source(c))
    req = {k: b[k] for k in ("project_id", "revision", "token")}
    req.update(action="cleanup")
    req[field] = value
    resp = c.post(f"{BASE}/{b['id']}/actions", json=req)
    assert resp.status_code in (404, 409, 422) and "do-not-echo" not in resp.text
    assert get(c, b)["rows"] == b["rows"]
    assert c.get(f"{BASE}/{b['id']}?project_id=12").status_code == 404


@pytest.mark.parametrize(
    "kind", ["deleted", "source_changed", "stale", "rejected", "snapshot_changed", "locked"]
)
def test_source_change_never_leaves_cleanup_unreachable(api, kind):
    c, sessions = api
    d = source(c)
    b = start(c, d)
    with sessions() as db:
        obj = db.get(Requirement, d["id"])
        if kind == "deleted":
            obj.deleted_at = datetime.utcnow()
        if kind == "stale":
            obj.stale = True
        if kind == "rejected":
            obj.review_status = "rejected"
        if kind == "locked":
            obj.locked = True
        if kind == "snapshot_changed":
            db.get(Document, obj.document_id).raw = "另一份材料"
        if kind == "source_changed":
            obj.description = "外部修改"
        db.commit()
    fresh = get(c, b)
    assert not fresh["source_current"] and fresh["count"] == b["count"] and not fresh["rows"]
    assert dataset(c, b).status_code == 409
    assert act(c, fresh, "exercise").status_code == 409
    assert act(c, fresh, "restore").status_code == 409
    assert act(c, fresh, "exercise_clean").status_code == 409
    assert c.post(BASE, json=payload(d)).status_code in (404, 409)
    assert result(act(c, fresh, "cleanup"))["count"] == 0


def test_project_change_and_active_scope(api):
    c, sessions = api
    a = source(c)
    b = source(c, PART, 12)
    x = start(c, a)
    y = start(c, b)
    assert c.post(BASE, json={**payload(a), "project_id": 12}).status_code == 404
    assert c.post(BASE, json={**payload(a), "edit_token": b["edit_token"]}).status_code == 409
    assert act(c, x, "cleanup", token=y["token"]).status_code == 409
    with sessions() as db:
        assert project_assets.project_asset_counts(db, 11)["fixture_batches"] == 1
        assert project_assets.project_archive_preview(db, 11)["fixture_batches"] == 1
    preview_a = result(c.delete("/api/projects/11"))
    assert preview_a["affected"]["fixture_batches"] == 1
    archived = result(c.delete("/api/projects/11?confirm=true"))
    assert archived["affected"] == preview_a["affected"]
    assert c.get(f"{BASE}/{x['id']}?project_id=11").status_code in (400, 404)
    assert result(c.get(BASE, params={"project_id": 0}))["total"] == 1
    assert get(c, y)["rows"] == y["rows"]
    from app.models import FixtureBatch

    with sessions() as db:
        item = db.get(FixtureBatch, x["id"])
        assert item.deleted_at and item.status == "cleaned" and item.rows == []
        assert db.get(FixtureBatch, y["id"]).deleted_at is None


@pytest.mark.parametrize(
    "corrupt", ["extra", "missing", "foreign", "wrong_type", "id", "state", "owner", "manifest"]
)
def test_cleanup_blocks_changed_manifest_and_preserves_foreign_rows(api, corrupt):
    from app.models import FixtureBatch

    c, sessions = api
    b = start(c, source(c))
    foreign = start(c, source(c, CHANGE))
    with sessions() as db:
        obj = db.get(FixtureBatch, b["id"])
        rows = deepcopy(obj.rows)
        if corrupt == "extra":
            rows.append({"id": "user-record", "fields": {"password": "do-not-echo"}})
        if corrupt == "missing":
            rows.pop()
        if corrupt == "foreign":
            rows[0] = foreign["rows"][0]
        if corrupt == "wrong_type":
            rows[0]["fields"] = False
        if corrupt == "id":
            rows[0]["id"] = "LAB-4-1"
        if corrupt == "state":
            obj.status = "changed"
        if corrupt == "owner":
            obj.preparation_id = 99999
        if corrupt == "manifest":
            obj.manifest = "0" * 64
        obj.rows = rows
        db.commit()
    locked = get(c, b)
    assert not locked["verified"] and locked["rows"] == [] and "do-not-echo" not in str(locked)
    assert dataset(c, b).status_code == 409
    for action in ["exercise", "cleanup", "restore", "exercise_clean"]:
        assert act(c, locked, action).status_code == 409
    assert c.delete("/api/projects/11?confirm=true").status_code == 409
    with sessions() as db:
        assert db.get(FixtureBatch, b["id"]).rows == rows
        assert db.get(Project, 11).status != "archived"
    assert get(c, foreign)["rows"] == foreign["rows"]


def test_write_fault_rolls_back_state_and_audit(api, monkeypatch):
    c, sessions = api
    d = source(c)
    b = start(c, d)
    from app.fixtures import batches

    original = batches.record

    def fail(*a, **kw):
        original(*a, **kw)
        if kw.get("action") == "cleanup":
            raise RuntimeError("simulated storage failure")

    monkeypatch.setattr(batches, "record", fail)
    with pytest.raises(RuntimeError, match="simulated storage"):
        act(c, b, "exercise_clean")
    assert get(c, b)["rows"] == b["rows"]
    assert len(get(c, b)["events"]) == 1
    monkeypatch.setattr(batches, "record", original)
    assert result(act(c, b, "exercise_clean"))["status"] == "cleaned"


def test_fixture_migration_is_reversible(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path/'migration.db'}"
    monkeypatch.setattr(settings, "database_url", url)
    cfg = _alembic_config()
    engine = create_engine(url)
    command.upgrade(cfg, "0043")
    before = set(inspect(engine).get_table_names())
    command.upgrade(cfg, "0044")
    assert set(inspect(engine).get_table_names()) == before | {"fixture_batch"}
    command.downgrade(cfg, "0043")
    assert set(inspect(engine).get_table_names()) == before
    command.upgrade(cfg, "0044")
    with sessionmaker(engine, expire_on_commit=False)() as db:
        from app.api.fixtures import FixtureStart
        from app.fixtures.batches import create
        from app.api.preparation import PreparationCreate, PreparationPreview
        from app.requirement import preparation_store as store

        db.add(Project(id=11, name="演练"))
        db.commit()
        d = store.preview(db, PreparationPreview(project_id=11, text=PART))
        d = store.create(
            db,
            PreparationCreate.model_validate(
                {
                    k: d[k]
                    for k in ("project_id", "text", "title", "sheet", "source_id", "source_token", "mode")
                }
            ),
        )
        b = create(db, FixtureStart.model_validate(payload(d)))
    command.downgrade(cfg, "0043")
    assert "fixture_batch" not in inspect(engine).get_table_names()
    command.upgrade(cfg, "0044")
    with engine.connect() as db:
        assert db.execute(text("select id,manifest from fixture_batch")).one() == (b["id"], b["token"])
        assert not db.execute(text("pragma foreign_key_check")).all()
    engine.dispose()


def test_exclusive_owner_and_manual_abandoned_cleanup(api):
    c, _ = api
    d = source(c)
    args = payload(d, exclusive=True)
    b = result(c.post(BASE, json=args))
    assert b["exclusive"] and args["request_id"] not in str(get(c, b))
    assert c.post(BASE, json=payload(d)).status_code == 409
    assert act(c, b, "exercise", release_abandoned=True).status_code == 409
    assert act(c, b, "cleanup", owner=uuid4().hex).status_code == 409
    assert c.delete("/api/projects/11?confirm=true").status_code == 409
    b = result(act(c, b, "exercise", owner=args["request_id"]))
    assert result(act(c, b, "cleanup", release_abandoned=True))["status"] == "cleaned"
    reused = result(c.post(BASE, json=args))
    assert reused["reused"] and reused["status"] == "cleaned"


@pytest.mark.parametrize("change", ["actor", "control", "untouched", "balance", "swap"])
def test_reference_check_stops_unexpected_mutation(api, monkeypatch, change):
    from app.fixtures import batches

    c, _ = api
    d = source(c, "用户下单后，系统生成订单，C端付全款、B端先付定金")
    b = start(c, d)
    modify = batches.transition

    def faulty(*a, **kw):
        rows = modify(*a, **kw)
        if change == "actor":
            rows[0]["fields"]["order_ref"] = "LAB-99"
        if change == "control":
            rows[-1]["fields"]["received"] = "3.00"
        if change == "untouched":
            rows[1]["fields"]["balance"] = "0.01"
        if change == "balance":
            rows[0]["fields"]["balance"] = "2.00"
        if change == "swap":
            rows[0], rows[1] = rows[1], rows[0]
        return rows

    monkeypatch.setattr(batches, "transition", faulty)
    assert act(c, b, "exercise_clean").status_code == 409
    assert get(c, b)["rows"] == b["rows"] and get(c, b)["revision"] == 1


def test_can_verify_corresponding_data_delta_on_reopen(api):
    c, _ = api
    b = start(c, source(c))
    failed = result(act(c, b, "interrupt"))
    diff = failed["delta"]
    assert len(diff) == 1 and diff[0]["id"] == b["rows"][0]["id"] and diff[0]["field"] == "state"
    assert diff[0]["before"] == "待审核" and diff[0]["after"] == "已审核待释放"
    assert get(c, b)["delta"] == diff
    assert result(act(c, failed, "restore"))["delta"] == []


@pytest.mark.parametrize("status", ["ready", "changed", "interrupted"])
def test_silent_template_change_never_rewrites_old_data(api, monkeypatch, status):
    import dataclasses
    from app.fixtures.recipes import CATALOG

    c, _ = api
    b = start(c, source(c))
    if status != "ready":
        b = result(act(c, b, "exercise" if status == "changed" else "interrupt"))
    recipe = CATALOG[b["recipe"]]
    first = {**recipe.initial[0], "state": "另一个状态"}
    monkeypatch.setitem(CATALOG, b["recipe"], dataclasses.replace(recipe, initial=(first, *recipe.initial[1:])))
    assert not get(c, b)["can_use"]
    assert dataset(c, b).status_code == 409
    assert act(c, b, "restore").status_code == 409
    assert result(act(c, b, "cleanup"))["count"] == 0


def test_real_story_title_and_batch_history_need_no_case_number_lookup(api):
    c, _ = api
    d = source(c)
    assert "4 人" not in d["title"] and "库存释放" in d["title"] and "4 人" in d["text"]
    b = start(c, d)
    assert b["source_title"] == d["title"]
    new = c.put(f"{API}/{d['id']}", json={**edit(d), "title": "需求已改名"})
    assert new.status_code == 200
    assert get(c, b)["source_title"] == d["title"]
    history = result(c.get(BASE, params={"project_id": 11}))
    assert history["items"][0]["source_title"] == d["title"]
    assert d["text"] not in str(history)


def test_every_recipe_has_a_real_counterexample_and_named_changed_fields():
    from app.fixtures.recipes import CATALOG, LABELS

    for key, recipe in CATALOG.items():
        rows = recipe.render(87, "ready")
        assert len(rows) >= 3
        assert all(k in LABELS for row in rows for k in row["fields"]), key
        for status in ("changed", "interrupted"):
            after = recipe.render(87, status)
            assert rows != after and rows[-1] == after[-1], key
            for a, b in zip(rows, after, strict=True):
                assert a["fields"].keys() == b["fields"].keys(), key


@pytest.mark.parametrize("material", [
    "经销商可以主动办理尾款退款，平台不能替其退款。",
    "经销商不得重复主动办理尾款退款。",
    "仅允许经销商主动办理尾款退款。",
    "经销商禁止直客主动申请尾款退款。",
    "物理房量为八间，同一房型在所有库存池的间数之和不能超过物理房量。",
    "物理房量为8。同一房型在所有库存池的间数之和不能超过物理房量。",
    "同一房型在所有库存池投放之和不得超过物理房量的 80%。",
    "同一房型的库存池配额合计不可超过物理容量的一半。",
])
def test_no_fixed_recipe_for_incompatible_preconditions(api, material):
    c, _ = api
    d = source(c, material)
    plan = result(c.get(f"{BASE}/plans/{d['id']}", params={"project_id": 11}))
    assert plan["recipe"] is None and not plan["active"]
    assert c.post(BASE, json=payload(d)).status_code == 422
    assert not result(c.get(BASE, params={"project_id": 11}))["total"]


@pytest.mark.parametrize("material", [
    "本次改为经销商不得主动发起尾款退款。", "不允许经销商主动申请尾款退款。",
    "尾款不支持经销商主动退款，其他角色按原权限处理。",
])
def test_explicit_dealer_limit_still_recommends_restricted_recipe(api, material):
    c, _ = api
    assert start(c, source(c, material))["recipe"] == "refund_rights"


def test_manual_capacity_option_discloses_fixed_total_before_preparing(api):
    c, _ = api
    d = source(c, "物理房量为八间，同一房型在所有库存池的间数之和不能超过物理房量。")
    plan = result(c.get(f"{BASE}/plans/{d['id']}", params={"project_id": 11}))
    option = next(opt for opt in plan["options"] if opt["key"] == "capacity")
    assert "上限 10" in option["description"] and "已分配 9" in option["description"]
    assert not result(c.get(BASE, params={"project_id": 11}))["total"]


@pytest.mark.parametrize("text, recipe", [
    ("同一个房型的库存池合计不能超过物理房量。", "capacity"),
    ("同一房型的库存池配额超配时禁止调低后重新提交。", None),
    ("同一房型的库存池配额上限等于物理容量的百分之八十。", None),
    ("非经销商禁止主动发起尾款退款。", None),
    ("取消经销商不得主动发起尾款退款的限制。", None),
])
def test_allow_same_room_object_not_an_explicit_quantity(text, recipe):
    from app.fixtures.recipes import recommend
    assert recommend([text]) == recipe
