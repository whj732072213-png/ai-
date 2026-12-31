"""变更表达不变承诺。反向动作和另一个对象不能被同一组词带偏。"""
import pytest
from app.casegen.preparation_cases import structured_plan
from app.requirement.preparation import preview_text
from app.requirement.preparation_rules import review_source
from app.requirement.semantic_review import quote_preserves_scope
from tests.test_design_depth import approve_all
from tests.test_design_guidance import prepare, progress
from tests.test_preparation import api

PHONE = "订单发货前可修改联系电话。订单发货后不得修改联系电话，即使收件人已打开展示旧状态的编辑页，保存时也必须拒绝"
SKIP = "批量导入员工清单时，工号重复的记录跳过，其余有效记录写入，页面显示被跳过的行号"
REJECT = "导入名单时只要有一个重复手机号，整批拒绝，所有行都不得写入"
ROUTE = "仅在付款前允许修改收货地址，已付款后申请修改由客服复核"
DOC = "。\n\n".join([PHONE, SKIP, REJECT, ROUTE]) + "。"


def check(text):
    d = preview_text(text + "。", False, with_actions=True)
    panel = d["action_preview"]
    assert d["analysis"]["rules"] == [text]
    assert panel["planned"] and not panel["pending"] and not panel["unmapped"]
    assert "整体回滚还是" not in str(d["sheet"])
    assert all(r["basis"] == text and r["line"] == 1 for r in panel["rows"])
    return panel["rows"]


@pytest.mark.parametrize(
    "subject,verb,label,actor",
    [
        ("订单", "发货", "联系电话", "收件人"),
        ("工单", "关闭", "服务时间", "客服"),
        ("合同", "签署", "联系人", "经办人"),
    ],
)
@pytest.mark.parametrize("sep", ["。", "。\n", "，"])
def test_two_statements_preserve_actor_field_and_state(subject, verb, label, actor, sep):
    first = f"{subject}{verb}前可修改{label}"
    last = f"{subject}{verb}后不得修改{label}，即使{actor}已打开展示旧状态的编辑页，保存时也必须拒绝"
    raw = first + sep + last
    rows = check(raw)
    assert len(rows) == 3
    assert [r["data"]["能否修改"] for r in rows] == [True, False, False]
    stale = rows[-1]
    assert verb in stale["outcome"] and "原值" in stale["outcome"] and "拦截" in stale["outcome"]
    assert actor in str(stale["steps"]) and "不刷新" in str(stale["steps"]) and label in stale["outcome"]
    assert not quote_preserves_scope(raw, first) and not quote_preserves_scope(raw, last)
    assert all(v["data"]["字段"] == label and label not in v["data"] for v in rows)


@pytest.mark.parametrize(
    "name,key,direction",
    [
        ("员工清单", "工号", "页面显示被跳过的行号"),
        ("设备清单", "设备编码", "结果显示被跳过的行号"),
        ("学员名单", "手机号", "结果中必须列出失败行号"),
        ("员工清单", "工号", ""),
    ],
)
def test_skip_records_use_the_confirmed_partial_policy(name, key, direction):
    raw = f"批量导入{name}时，{key}重复的记录跳过，其余有效记录写入" + ("，" + direction if direction else "")
    rows = check(raw)
    assert len(rows) == 2 + bool(direction)
    assert all(r["data"]["判重字段"] == key and r["data"]["有效数据行"] == [1, 3] for r in rows)
    assert "第 1、3" in rows[1]["outcome"] and "应写入" in rows[1]["outcome"]
    assert "第 2、4" in rows[0]["outcome"] and "不得写入" in rows[0]["outcome"]
    if direction:
        assert "行号" in rows[2]["outcome"] and "表头" in rows[2]["question"]
        if direction.startswith("页面"):
            assert "页面" in str(rows[2]["steps"])


@pytest.mark.parametrize(
    "name,key,counter",
    [
        ("名单", "手机号", "一个"),
        ("商品目录", "货号", "一个"),
        ("客户名单", "客户编号", "一条"),
    ],
)
def test_one_bad_row_is_enough_and_the_entire_batch_rejected(name, key, counter):
    rows = check(f"导入{name}时只要有{counter}重复{key}，整批拒绝，所有行都不得写入")
    assert len(rows) >= 2
    assert all("应写入" not in r["outcome"] and "列出" not in r["outcome"] for r in rows)
    assert any("整批拒绝" in r["outcome"] for r in rows)
    offsets = set()
    for r in rows:
        d = r["data"]
        assert d["判重字段"] == key and len(d["重复数据行"]) == 1
        assert set(d["重复数据行"] + d["有效数据行"]) == {1, 2, 3, 4}
        offsets.update(d["重复数据行"])
        assert "不得写入" in r["outcome"] and "存量" in str(r) and "批次" in str(r["steps"])
        assert key not in d
    assert 4 in offsets and min(offsets) < 4


@pytest.mark.parametrize(
    "action,field,owner,review",
    [
        ("付款", "收货地址", "客服", "复核"),
        ("签收", "联系人", "主管", "审核"),
        ("出库", "配送方式", "仓管员", "审批"),
    ],
)
def test_review_is_not_a_ban_or_an_automatic_acceptance(action, field, owner, review):
    raw = f"仅在{action}前允许修改{field}，已{action}后申请修改由{owner}{review}"
    rows = check(raw)
    assert len(rows) >= 2
    assert all(field in r["title"] and action in r["outcome"] and "发货" not in str(r) for r in rows)
    assert any("新值" in r["outcome"] and action + "前" in r["outcome"] for r in rows)
    later = next(r for r in rows if owner + review in r["outcome"])
    assert "申请" in later["outcome"] and "待办" in str(later["steps"]) and owner in str(later["steps"])
    assert "编号" in str(later["steps"]) and "原值" in later["outcome"]
    assert all(v not in later["outcome"] for v in ("禁止修改", "必须拒绝", "应被拦截", "自动通过", "一定成功"))
    assert "通过" in later["question"]


@pytest.mark.parametrize(
    "text",
    [
        PHONE.replace("不得修改联系电话", "不得修改收货地址"),
        PHONE.replace("订单发货后", "订单付款后"),
        PHONE.replace("必须拒绝", "允许保存"),
        PHONE.replace("订单发货后", "提单发货后"),
        SKIP.replace("写入，", "是否写入，"),
        SKIP.replace("跳过，", "不跳过，"),
        SKIP.replace("其余有效", "其余无效"),
        REJECT.replace("都不得写入", "仍然允许写入"),
        REJECT + "，但存量客户除外",
        ROUTE.replace("客服", "谁") + "？",
        ROUTE.replace("已付款后", "已签收后"),
        ROUTE.replace("由客服", "无需客服"),
        ROUTE + "，但企业客户免审",
        ROUTE.replace("由客服", "由客服或主管"),
        "示例：" + SKIP,
        "待确认：" + PHONE,
        "历史版本：" + ROUTE,
    ],
)
def test_no_inconsistent_direction_or_blindly_trusted_reviewer(text):
    rows = [r for q in review_source(text).eligible for r in structured_plan(q, text).items]
    assert not any(r.outcome for r in rows)


@pytest.mark.parametrize("event,subject,field", [("发货", "订单", "联系电话"), ("关闭", "工单", "服务时间")])
def test_repeated_field_may_remain_editable_after_the_event(event, subject, field):
    first = f"{subject}{event}前可修改{field}"
    last = f"{subject}{event}后可继续修改{field}"
    rows = check(first + "。" + last)
    assert len(rows) == 2 and all(r["data"]["能否修改"] for r in rows)
    assert all("新值" in r["outcome"] and "拦截" not in r["outcome"] for r in rows)
    assert event + "后" in rows[1]["outcome"] and "对照" in str(rows[1]["steps"])
    opposite = first + "，" + f"{subject}{event}后不得修改{field}"
    assert review_source(first + "。" + last + "。" + opposite).conflicts


def test_trigger_phrase_alone_cannot_imply_whole_batch_rejection():
    raw = "导入名单时只要有一个重复手机号，就只拒绝重复行，其他有效行照常导入"
    rows = check(raw)
    assert any("应写入" in r["outcome"] for r in rows)
    assert not any("整批拒绝" in r["outcome"] for r in rows)


@pytest.mark.parametrize(
    "story,words",
    [
        (ROUTE.replace("已付款后", "已签收后"), ("付款", "签收", "之间")),
        (ROUTE.replace("由客服", "无需客服"), ("无需客服复核", "生效")),
        (ROUTE + "，但企业客户免审", ("企业客户", "免审", "生效")),
        ("仅在出库前允许修改配送方式，已出库后申请修改无需主管审批", ("无需主管审批", "生效")),
    ],
)
def test_ambiguous_review_route_only_provides_a_manual_comparison(story, words):
    view = preview_text(story, False, with_actions=True)["action_preview"]
    assert not view["rows"] and view["unmapped"] == 1
    guide = view["gaps"][0]["guide"]
    assert all(word in guide["question"] for word in words)
    assert "编号" in str(guide["steps"]) and "生效" in str(guide["steps"])
    assert "本项判定" not in str(guide) and "由谁按哪些条件判定通过" not in str(guide)


def test_same_import_cannot_be_both_atomic_and_partial():
    raw = SKIP + "。" + REJECT.replace("名单", "员工清单").replace("手机号", "工号")
    assert review_source(raw).conflicts and not review_source(raw).eligible


def test_full_flow_keeps_separate_subjects_and_no_redundant_batch_prompt(api):
    d = preview_text(DOC, False, with_actions=True)
    v = d["action_preview"]
    assert v["eligible"] == 4 and not v["pending"] and not v["unmapped"]
    assert "整体回滚还是" not in str(d["sheet"]) and "逐条重试" not in str(d["sheet"])
    assert all(row["basis"] in DOC.splitlines()[row["line"] - 1] for row in v["rows"])
    rid, pids, cids = prepare(api, DOC)
    assert len(pids) == 4 and len(cids) == v["planned"]
    approve_all(api[0], pids, cids)
    report = progress(api[0], rid, collect=True)
    checks = report["source_coverage"]["checks"]
    assert checks["covered"] == checks["planned"] == len(cids)
    assert len(report["bundle"]["items"]) == len(cids)
