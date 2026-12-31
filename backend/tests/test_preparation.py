"""104. A preview is a discussion aid. No requirement, approval or execution on preview."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.db import Base, get_db
from app.main import app
from app.models import (
    Document,
    DocumentVersion,
    Evidence,
    Execution,
    Project,
    Requirement,
    ReviewRecord,
    ReviewWorksheet,
)

API = "/api/requirements/preparation"
RISK = "渠道期票兑换后未核销，平台仍允许退款，存在资金风险"
TICKET = "优化渠道期票退款流程，实现期票兑换后自动核销，杜绝未核销退款的资金风险"
HR = "入职登记需校验五项内容：入职日期不早于 Offer 确认日期；组织单元存在且状态为生效；岗位与职级组合在岗位目录中存在；薪资方案已配置且生效；证件号码未重复。任一校验不通过则阻断入职，并提示具体原因。"


@pytest.fixture
def api(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path}/preview.db", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    with sessions() as db:
        db.add_all(
            [
                Project(id=11, name="测试 A"),
                Project(id=12, name="测试 B"),
                Project(id=13, name="已归档", status="archived"),
            ]
        )
        db.commit()

    def override():
        with sessions() as db:
            yield db

    app.dependency_overrides[get_db] = override
    try:
        yield TestClient(app), sessions
    finally:
        app.dependency_overrides.pop(get_db)
        engine.dispose()


def preview(client, text, **kw):
    res = client.post(API + "/preview", json={"text": text, **kw})
    assert res.status_code == 200, res.text
    return res.json()


def test_preview_read_only_scope_and_risk(api, monkeypatch):
    client, sessions = api
    from app.core import llm_client

    monkeypatch.setattr(llm_client, "_client", lambda *_: pytest.fail("implicit model"))
    result = preview(client, RISK + "。\n" + TICKET + "。")
    assert result["analysis"] == {"rules": [TICKET], "context": [RISK], "unclear": []}
    sheet = str(result["sheet"])
    assert all(word in sheet for word in ["同一张票", "回执", "放款", "触发来源", "退款申请", "清理"])
    assert not any(word in sheet for word in ["5分钟", "必须拒绝", "一律拒绝"])
    with sessions() as db:
        for cls in (Requirement, Document, DocumentVersion, ReviewRecord, Execution, ReviewWorksheet):
            assert db.query(cls).count() == 0


@pytest.mark.parametrize(
    "text",
    [
        "优化一下",
        "退款是否需要审批？",
        "建议管理员可以导出所有薪资",
        "旧系统仅有功能权限，没有数据范围控制，区域 HR 可以查看全公司员工薪资，存在合规风险。",
        "经销商允许主动退款。经销商禁止主动退款。",
        "退款金额必须大于1元。退款金额必须大于2元。",
    ],
)
def test_no_false_rules(api, text):
    result = preview(api[0], text)
    assert not result["analysis"]["rules"] and result["sheet"]["questions"]
    assert "待确认" in str(result["sheet"])


def test_specific_observations(api):
    result = preview(api[0], HR)
    assert all(x in str(result["sheet"]) for x in ["证件", "岗位", "早于", "阻断", "原因", "档案"])
    assert "证件号码未重复" in str(result["analysis"]["rules"])
    result = preview(api[0], "开航当天手动同步游客实名制信息至外部系统，后续每小时自动同步一次。")
    assert all(x in str(result["sheet"]) for x in ["手动", "自动", "每小时", "外部"])
    result = preview(api[0], "仅在审批通过后，区域 HR 才能查看本区域薪资，但外包人员除外。")
    assert result["analysis"]["rules"] == ["仅在审批通过后，区域 HR 才能查看本区域薪资，但外包人员除外"]
    assert "本区域" in str(result["sheet"])


@pytest.mark.parametrize(
    "data",
    [
        {"text": " "},
        {"text": "。。。"},
        {"text": "长" * 6001},
        {"text": "密码：secret-value"},
        {"text": "原文", "project_id": False},
        {"text": "原文", "project_id": 13},
        {"text": "原文", "mode": "supplement"},
        {"text": "原文", "source_id": 5},
        {"text": "原文", "review_status": "approved"},
    ],
)
def test_invalid_inputs(api, data):
    res = api[0].post(API + "/preview", json=data)
    assert res.status_code in (400, 422) and "secret-value" not in res.text


def test_model_can_only_choose_a_focus_for_an_intact_quote(api, monkeypatch):
    from app.requirement import preparation

    client, _ = api
    local = preview(client, TICKET)

    def fail(*args):
        raise TimeoutError("secret-value")

    monkeypatch.setattr(preparation, "_suggest", fail)
    failed = preview(client, TICKET, assist=True)
    assert failed["sheet"] == local["sheet"] and "secret-value" not in str(failed)
    for bad in ["兑换后自动核销", "必须在5分钟内核销"]:
        monkeypatch.setattr(preparation, "_suggest", lambda *_: (bad, "重复提交"))
        result = preview(client, TICKET, assist=True)
        assert result["sheet"] == local["sheet"] and "本地" in result["notice"]
    monkeypatch.setattr(preparation, "_suggest", lambda *_: (TICKET, "重复提交"))
    result = preview(client, TICKET, assist=True)
    assert result["analysis"] == local["analysis"]
    assert "模型建议" in str(result["sheet"]["questions"])


def body(d):
    return {k: d[k] for k in ("text", "mode", "project_id", "source_id", "source_token", "title", "sheet")}


def save(client, d):
    result = client.post(API, json=body(d))
    assert result.status_code == 200, result.text
    return result.json()


def edit(d):
    return {k: d[k] for k in ("project_id", "title", "sheet", "edit_token")}


def read(client, rid, project=11):
    return client.get(f"{API}/{rid}", params={"project_id": project})


def test_review_shows_sheet_questions_without_opening_or_resolving_formal_tasks(api):
    client, sessions = api
    draft = preview(client, "同一员工一天只能申请一次。已撤回的申请仍计入次数。已撤回的申请不计入次数。", project_id=11)
    draft["sheet"]["questions"] = [
        {"question": "撤回后能否再次申请？", "answer": ""},
        {"question": "跨天时如何计算？", "answer": "待业务确认"},
    ]
    saved = save(client, draft)
    rid = saved["id"]
    url = f"/api/requirements/{rid}"
    details = client.get(url).json()
    assert details["requirement"]["preparation_questions"] == {
        "state": "current", "items": saved["sheet"]["questions"], "editable": True,
    }
    assert not details["clarifications"] and not details["requirement"]["analysis_notes"]
    assert "preparation_questions" not in client.get("/api/requirements?project_id=11").json()["items"][0]
    with sessions() as db:
        requirement = db.get(Requirement, rid)
        assert requirement.review_status == "needs_review" and not requirement.locked
        assert db.query(ReviewRecord).filter_by(target_id=rid, target_type="requirement").count() == 1
        requirement.review_status = "approved"
        requirement.locked = True
        db.commit()
    summary = client.get(url).json()["requirement"]["preparation_questions"]
    assert summary["state"] == "current" and summary["items"] and not summary["editable"]
    with sessions() as db:
        db.get(Requirement, rid).description = "已被人工改写的正文"
        db.commit()
    assert client.get(url).json()["requirement"]["preparation_questions"] == {"state": "historical", "items": []}
    with sessions() as db:
        db.get(DocumentVersion, saved["document_version_id"]).raw = "快照不一致"
        db.commit()
    assert client.get(url).json()["requirement"]["preparation_questions"] == {"state": "unavailable", "items": []}


@pytest.mark.parametrize("missing", ["snapshot_hash", "source_id", "revision", "questions", "answer"])
def test_incomplete_saved_sheet_keeps_the_requirement_readable_without_dangling_answers(api, missing):
    client, sessions = api
    draft = preview(client, HR, project_id=11)
    draft["sheet"]["questions"] = [{"question": "什么时候生效？", "answer": "曾经收到的答复"}]
    saved = save(client, draft)
    rid = saved["id"]
    with sessions() as db:
        row = db.get(Requirement, rid)
        info = deepcopy(row.meta["preparation"])
        if missing == "questions":
            del info["sheet"]["questions"]
        elif missing == "answer":
            del info["sheet"]["questions"][0]["answer"]
        else:
            del info[missing]
        row.meta = {**row.meta, "preparation": info}
        db.commit()
    result = client.get(f"/api/requirements/{rid}")
    assert result.status_code == 200
    record = result.json()["requirement"]
    assert record["preparation_questions"] == {"state": "unavailable", "items": []}
    assert record["review_status"] == "needs_review" and record["id"] == rid
    assert read(client, rid).status_code == 409


def test_snapshot_isolation_audit_and_duplicates(api):
    client, sessions = api
    d = preview(client, HR)
    assert client.post(API, json=body(d)).status_code == 422
    d.update(project_id=11, title="同名")
    d["sheet"]["questions"][0]["answer"] = "人工填写"
    first = save(client, d)
    retry = save(client, d)
    assert retry["duplicate"] and retry["id"] == first["id"]
    other = save(client, {**preview(client, TICKET, project_id=11), "title": "同名"})
    assert other["id"] != first["id"]
    assert read(client, first["id"], 12).status_code == 404
    assert read(client, first["id"]).json()["sheet"] == first["sheet"]
    results = client.get(API + "/sources?project_id=11&q=同名").json()
    assert {x["id"] for x in results["items"]} == {first["id"], other["id"]}
    assert client.get(API + "/sources?project_id=12").json()["total"] == 0
    with sessions() as db:
        r = db.get(Requirement, first["id"])
        assert r.manual_edited and r.review_status == "needs_review" and not r.locked
        assert r.description == db.get(Document, r.document_id).raw == HR
        assert db.get(DocumentVersion, r.document_version_id).raw == HR
        assert db.query(Evidence).filter_by(target_type="requirement", target_id=r.id).one().quote == HR
        assert db.query(ReviewRecord).filter_by(target_id=r.id, target_type="requirement").count() == 1
        assert db.query(Document).count() == db.query(Requirement).count() == 2
        assert db.query(Execution).count() == db.query(ReviewWorksheet).count() == 0


def test_parallel_create_edit_and_lost_response(api):
    client, sessions = api
    d = preview(client, TICKET, project_id=11)
    with ThreadPoolExecutor(4) as pool:
        rows = list(pool.map(lambda _: save(client, d), range(4)))
    assert len({row["id"] for row in rows}) == 1 and sum(not r["duplicate"] for r in rows) == 1
    r = rows[0]
    path = f"{API}/{r['id']}"
    with ThreadPoolExecutor(2) as pool:
        edits = list(pool.map(lambda title: client.put(path, json={**edit(r), "title": title}), ("手改 A", "手改 B")))
    assert sorted(e.status_code for e in edits) == [200, 409]
    latest = read(client, r["id"]).json()
    assert latest["revision"] == 2 and latest["title"].startswith("手改")
    assert save(client, d)["title"] == latest["title"]
    with sessions() as db:
        assert db.query(ReviewRecord).count() == 2


def test_supplement_vs_full_and_reverse_lookup(api):
    client, sessions = api
    old = save(client, preview(client, TICKET + "。核销时限为5分钟。", project_id=11))
    with sessions() as db:
        req = db.get(Requirement, old["id"])
        req.review_status, req.locked = "approved", True
        db.commit()
    extra = "核销时限为2分钟。"
    scope = dict(project_id=11, source_id=old["id"])
    d = preview(client, extra, mode="supplement", **scope)
    assert d["changes"]["removed"] == [] and "不视为删除" in d["changes"]["impact"]
    a = save(client, d)
    assert a["text"] == extra and a["source"]["title"] == old["title"]
    b = save(client, preview(client, TICKET + "。" + extra, mode="revision", **scope))
    assert b["changes"]["kept"] == [TICKET] and b["changes"]["removed"] == ["核销时限为5分钟"]
    assert b["changes"]["added"] == ["核销时限为2分钟"]
    assert {x["id"] for x in read(client, old["id"]).json()["related"]} == {a["id"], b["id"]}
    assert client.put(API + "/" + str(old["id"]), json=edit(read(client, old["id"]).json())).status_code == 409
    with sessions() as db:
        req = db.get(Requirement, old["id"])
        assert req.review_status == "approved" and req.locked and not req.stale
        assert req.description == old["text"] and db.get(Requirement, b["id"]).review_status == "needs_review"
        assert db.query(Document).count() == 3


@pytest.mark.parametrize("change", ["source", "version", "deleted", "stale", "archive", "moved", "locked"])
def test_recheck_source_at_write(api, change):
    client, sessions = api
    r = save(client, preview(client, TICKET, project_id=11))
    d = preview(client, "补充回执。", mode="supplement", project_id=11, source_id=r["id"])
    assert client.post(API, json={**body(d), "project_id": 12}).status_code == 404
    assert client.post(API, json={**body(d), "source_token": "0" * 64}).status_code == 409
    with sessions() as db:
        row = db.get(Requirement, r["id"])
        doc = db.get(Document, row.document_id)
        if change == "source":
            row.description += "人工修订"
        if change == "version":
            doc.version += 1
        if change == "deleted":
            row.deleted_at = row.created_at
        if change == "stale":
            row.stale = True
        if change == "moved":
            doc.project_id = 12
        if change == "locked":
            row.locked = True
        if change == "archive":
            db.get(Project, 11).status = "archived"
        db.commit()
    assert client.post(API, json=body(d)).status_code in (400, 404, 409)
    assert client.put(f"{API}/{r['id']}", json=edit(r)).status_code in (400, 404, 409)
    with sessions() as db:
        assert db.query(Requirement).count() == 1
        assert db.query(ReviewRecord).count() == 1


def test_compare_only_selected_legacy_item(api):
    client, sessions = api
    with sessions() as db:
        doc = Document(project_id=11, name="长文档", raw=HR + "。无关部门规则。", content_hash="old")
        db.add(doc)
        db.flush()
        db.add(
            Requirement(id=921, project_id=11, document_id=doc.id, title="入职", description=HR, manual_edited=True)
        )
        db.commit()
    d = preview(client, "日期规则需调整。", project_id=11, source_id=921, mode="revision")
    assert d["source"]["text"] == HR and "无关部门" not in str(d)
    assert client.get(API + "/sources?project_id=11&q=921").json()["items"][0]["title"] == "入职"
    assert client.post(API, json={**body(d), "analysis": {"rules": ["虚构"]}}).status_code == 422
    saved = save(client, d)
    with sessions() as db:
        req = db.get(Requirement, 921)
        req.deleted_at = req.created_at
        db.commit()
    after = read(client, saved["id"]).json()
    assert after["read_only"] and after["source"] is None and after["changes"] is None
    assert HR not in str(after)


@pytest.mark.parametrize(
    "text,rule,exclude",
    [
        ("本阶段只开放站内信，不发送短信。以后考虑支持邮件。", "不发送短信", "邮件"),
        ("已确认订单禁止取消，能否申请延期？草稿允许取消。", "禁止取消", "申请延期"),
        ("提示“确认付款吗？”后按取消不得扣款。", "“确认付款吗？”后按取消不得扣款", ""),
        ("当前访客可以下载报价，改造后禁止访客下载报价。", "改造后禁止", "当前"),
        ("历史申请仅本人可读。经理不可见。", "仅本人可读", ""),
        ("下线后次日零点撤销查看权限。", "零点撤销", ""),
        ("限本区且经审批时，主管可代办。其他地区不变。", "其他地区不变", ""),
        ("每人最多领取 2 张餐券。每人最多领取 3 张餐券。", "", "餐券"),
    ],
)
def test_language_scope(api, text, rule, exclude):
    d = preview(api[0], text)
    assert rule in str(d["analysis"]["rules"])
    if exclude:
        assert exclude not in str(d["analysis"]["rules"])
    if not rule:
        assert "冲突" in str(d["sheet"]["questions"])


def test_money_and_large_scope(api):
    for op in ["不超过", "低于"]:
        d = preview(api[0], f"实付金额{op} 100.00 元免服务费。")
        assert "是否包含等值" not in str(d["sheet"]["questions"])
        assert all(x in str(d["sheet"]["scenarios"]) for x in ["99.99", "100.00", "100.01"])
    last = "已锁定账户禁止自动转账"
    d = preview(api[0], "。".join([f"分组 {i} 支持导出" for i in range(50)] + [last]))
    assert "抽样" in d["notice"] and last in str(d["sheet"]["scenarios"])


def test_snapshot_on_external_edit_and_reconfirm(api):
    c, sessions = api
    old = save(c, preview(c, HR, project_id=11))
    details = dict(project_id=11, mode="supplement", source_id=old["id"])
    extra = save(c, preview(c, TICKET, **details))
    assert "补充" in preview(c, HR, project_id=11, mode="revision", source_id=extra["id"])["changes"]["impact"]
    with sessions() as db:
        db.get(Requirement, old["id"]).description = "独立修改后的新正文"
        db.commit()
    check = read(c, old["id"]).json()
    assert check["text"] == HR and check["read_only"]
    assert read(c, extra["id"]).json()["read_only"]
    new = save(c, preview(c, TICKET, **details))
    assert new["id"] != extra["id"] and not new["read_only"]
    assert save(c, preview(c, TICKET, **details))["id"] == new["id"]
    with sessions() as db:
        db.get(DocumentVersion, old["document_version_id"]).raw = "错误原文"
        db.commit()
    assert read(c, old["id"]).status_code == 409


@pytest.mark.parametrize(
    "text,required,excluded",
    [
        ("每日 08:30 开始报到，17:45 后停止。", "08:30", ""),
        ("当前版本须支持离线登录。下一版本计划支持消息提醒。", "离线登录", "消息提醒"),
        ("办结后不可编辑，可以删除吗？", "不可编辑", "删除"),
        ("停用时弹出「确定停用吗？」。", "「确定停用吗？」", ""),
        ("当 sessions != 0 且 quota <= 2 时禁止禁用租户。", "sessions != 0", ""),
        ("草稿仍可下载。", "仍可下载", ""),
    ],
)
def test_intact_condition(api, text, required, excluded):
    d = preview(api[0], text)
    assert required in str(d["analysis"]["rules"])
    if excluded:
        assert excluded not in str(d["analysis"]["rules"])
    if "08:30" in text:
        assert "08:30" in d["title"]


def test_no_implied_scope_or_side_in_draft(api):
    c = api[0]
    d = preview(c, "当前经销商仍可直接退尾款。改版后经销商不得发起尾款退款。")
    assert "仍可" not in str(d["sheet"]) and "仍可" not in d["title"]
    d = preview(c, "到账要尽快，大客户特殊处理。")
    assert "冲突" not in d["title"]
    d = preview(c, "访客可以下载报价。访客不得下载报价。")
    assert "冲突" in d["title"] and "可以" not in d["title"]
    assert "复现「访客可以" not in str(d["sheet"])
    d = preview(c, "超时只告警，不自动退款。")
    assert "发起退款申请" not in str(d["sheet"])
    d = preview(c, "已签收的包裹禁止重复签收。")
    assert "金额" not in str(d["sheet"])
    d = preview(c, "导出文件保留原始格式。")
    assert "权限" not in str(d["sheet"])


@pytest.mark.parametrize(
    "op,include",
    [
        ("不得低于", True),
        ("不得高于", True),
        ("不得超过", True),
        ("不应超过", True),
        ("未超过", True),
        ("未达到", False),
        ("不等于", False),
        ("!=", False),
        (">=", True),
        (">", False),
    ],
)
def test_complete_operator(op, include):
    from app.requirement.preparation import preview_text

    d = preview_text(f"金额{op}80.00元时触发复核。", False)
    verdict = "等值满足" if include else "等值不满足"
    assert verdict + "「" + op + "80.00元」" in d["sheet"]["checks"]


@pytest.mark.parametrize(
    "text",
    [
        "客户端版本号 >= 2.10.3 才支持导入。",
        "金额达到 1,000.00 元时需要主管审核。",
        "重量不超过 20 件（不含 20 件）。",
        "实付金额低于 80 元（含 80 元）。",
        "禁止金额不超过 10 元。",
    ],
)
def test_no_false_equal_decision(text):
    from app.requirement.preparation import preview_text

    d = preview_text(text, False)
    assert not any(x in str(d["sheet"]) for x in ("等值满足", "等值不满足", "2.09", "000.00、"))


def test_numerically_equivalent_limits():
    from app.requirement.preparation import preview_text

    d = preview_text("每人每天限领 1 张卡。每人每天限领 1.0 张卡。", False)
    assert "冲突" not in str(d)


@pytest.mark.parametrize(
    "status,locked,reuse",
    [("needs_review", False, True), ("approved", True, True), ("rejected", False, False), ("draft", True, True)],
)
def test_protection_and_design_reuse_are_separate(api, status, locked, reuse):
    c, sessions = api
    item = save(c, preview(c, HR, project_id=11))
    with sessions() as db:
        r = db.get(Requirement, item["id"])
        r.locked, r.review_status = locked, status
        db.commit()
    d = read(c, item["id"]).json()
    assert d["can_reuse"] is reuse
    if status in {"approved", "rejected"} or locked:
        assert d["read_only"]
        assert c.put(f"{API}/{d['id']}", json=edit(d)).status_code == 409
    with sessions() as db:
        db.get(Requirement, item["id"]).description = "外部修改"
        db.commit()
    assert not read(c, item["id"]).json()["can_reuse"]


def test_exchange_does_not_invent_refund(api):
    d = preview(api[0], "订单可进行改签（补差价不退款）。")
    assert "发起退款申请" not in str(d["sheet"])
    assert "改签" in d["sheet"]["scenarios"][0]["label"]
    assert "流水" in d["sheet"]["scenarios"][0]["expected"]


@pytest.mark.parametrize("heading", ["背景：", "【需求背景】", "## 现状", "当前情况"])
def test_outline_and_bullets(api, heading):
    text = heading + "\n• 全体可以导出薪资。\n• 自动生成月结单。\n【本期改动】\n" "1. 仅授权财务可以导出薪资。\n【暂不实现】\n• 自动发送工资单。\n待确认：是否放开外包审批？"
    d = preview(api[0], text)
    groups = d["analysis"]
    assert len(groups["context"]) == 2 and len(groups["rules"]) == 1
    assert "发送工资单" in str(groups["excluded"]) and "发送工资单" not in str(d["sheet"])
    assert d["title"].startswith("仅授权财务") and "全体" not in d["sheet"]["checks"]
    assert all(s in text for values in groups.values() for s in values)


@pytest.mark.parametrize(
    "text,words",
    [
        ("目标：过期折扣券不得兑换，会员券仍可正常兑换。", "过期折扣券"),
        ("1. 申请提交前需填写收款方式。", "收款方式"),
        ("旧系统不支持更换日期，新版本支持更换日期；暂不支持退款。", "新版本支持更换日期"),
        ("访客无需登录就能查看公开页面。", "无需登录"),
    ],
)
def test_useful_title(api, text, words):
    d = preview(api[0], text)
    assert words in d["title"] and "旧系统" not in str(d["analysis"]["rules"])


@pytest.mark.parametrize(
    "text, key",
    [
        ("班次定义包含上班时间、下班时间、允许迟到分钟数、允许早退分钟数、是否跨天、休息时长六项参数。", "跨日"),
        ("离职流程包含交接确认、资产归还、权限回收、薪资结算四个必经节点，任一节点未完成不得办结。", "逐个"),
        ("在入职当日建立员工档案。", "入职"),
        ("调薪生效后，历史薪资记录保留，查询时按时间点返回当时的薪资标准。", "生效前"),
        ("各险种比例按城市配置。", "城市"),
        ("合同期 1 年以内不超过 1 个月。", "个月"),
    ],
)
def test_historical_criteria(api, text, key):
    d = preview(api[0], text)
    assert d["analysis"]["rules"] and key in str(d["sheet"]["scenarios"][0])


@pytest.mark.parametrize(
    "text",
    [
        "仅当前用户可以取消本人提交的出差申请。",
        "当前租户的管理员只能查询本租户的数据，跨租户查询必须拒绝。",
        "当前订单的折扣不得影响其他订单。",
        "当前操作员必须先完成复核，才能进入结算。",
        "当前系统需要支持在同一个窗口内反复修改，不得覆盖未保存的答复。",
    ],
)
def test_current_subject_is_not_current_state(api, text):
    groups = preview(api[0], text + "当前经销商仍可直接退尾款。")["analysis"]
    assert groups["rules"] == [text.rstrip("。")] and groups["context"] == ["当前经销商仍可直接退尾款"]


# The all-project inbox should find the preparation just saved, even behind a full review queue.
def test_recent_arrivals_are_sorted_before_pagination_without_changing_review_rank(api):
    from datetime import datetime, timedelta

    client, sessions = api
    stamp = datetime(2026, 1, 2)
    with sessions() as db:
        for index in range(1, 26):
            db.add(Requirement(
                id=index, document_id=1, project_id=11, title="待澄清",
                review_status="needs_review", reasoning_type="unknown", priority="P0",
                created_at=stamp - timedelta(days=1),
            ))
        for index in (30, 31, 32):
            db.add(Requirement(
                id=index, document_id=2, project_id=12, title="同名新稿",
                review_status="needs_review", reasoning_type="explicit", priority="P2",
                created_at=stamp, stale=index == 32,
            ))
        db.add(Requirement(id=999, document_id=2, project_id=12, title="较早录入后被编辑",
                           review_status="needs_review", reasoning_type="explicit",
                           updated_at=stamp + timedelta(days=5), created_at=stamp - timedelta(days=3)))
        db.add(Requirement(id=1001, document_id=2, project_id=12, title="已删除",
                           review_status="needs_review", created_at=stamp, deleted_at=stamp))
        db.add(Requirement(id=1002, document_id=2, project_id=12, title="已复核",
                           review_status="approved", created_at=stamp))
        db.commit()

    def ids(**params):
        response = client.get("/api/requirements", params={"review_status": "needs_review", **params})
        assert response.status_code == 200
        data = response.json()
        return [row["id"] for row in data["items"]], data["total"]

    assert ids() == ids(sort="review") == (list(range(25, 5, -1)), 29)
    page, total = ids(sort="recent")
    assert total == 29 and page == [32, 31, 30] + list(range(25, 8, -1))
    assert ids(sort="recent", page=2) == (list(range(8, 0, -1)) + [999], 29)
    assert ids(sort="recent", ids="30,31,32,1001,1002", stale=False) == ([31, 30], 2)
    assert ids(sort="recent", project_id=12, reasoning_type="explicit", stale=False) == ([31, 30, 999], 3)
    assert ids(sort="recent", document_id=2, review_status="all") == ([1002, 32, 31, 30, 999], 5)


@pytest.mark.parametrize("sort", ["", "recently", "created_at"])
def test_requirement_sort_rejects_unknown_values(api, sort):
    client, _ = api
    assert client.get("/api/requirements", params={"sort": sort}).status_code == 422
