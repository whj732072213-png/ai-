"""115. 真实业务原话与反例，背景、冲突和只读操作不能变为交易。"""
import pytest

from app.requirement.preparation import preview_text
from app.requirement.version_examples import comparisons
from tests.test_preparation import API, api, edit, preview, read, save

AMOUNT = "下半区维护 「核准扣费/退票费 (¥)」、必填的 「最终核准退款金额 (¥)」（系统自动计算并提示与申请额差异）以及 「审核备注与意见」；"
DECIDE = "根据审核结论点击底部 「驳回退款申请」 或 「同意并退款」。"
SCOPE = "预期结果：在「维护配额」或「价格政策」点击 「保存」 后，修改仅对当前选中航次即时生效，分销端及代客下单立即可见最新可售余房与报价。"
CABIN = "必填校验：若左侧已选中具体游轮，弹窗将自动带出当前船舶；若左侧停留在「全部船舶」，则须在弹窗内手动必选 「 船舶」；填写必填的 「 船舱名称」（建议标明楼层便于辨识，如 \x60豪华阳台标准舱\x60、\x60行政套房舱\x60）；"
FARE = "按航段独立维护当前选中航次的领队/全陪导游票价，保存后作为本航次独立价格快照（不受后续模板改动影响）。"
LIMIT = "硬性校验：同一房型在所有库存池中投放的间数之和不得超过该房型的物理房量；未分配进池的房量将默认保留在船方手中。"


@pytest.mark.parametrize("text,topic", [
    (CABIN, "船舶"), (SCOPE, "航次"), (FARE, "航次"), (LIMIT, "房型"),
    ("操作员只能导出当前选中的部门的记录。", "部门"), ("切换后仅可查询当前选定的仓库。", "仓库"),
])
def test_current_object_is_a_condition_not_old_behavior(api, text, topic):
    c, _ = api
    draft = preview(c, text, project_id=11)
    assert draft["analysis"]["rules"] == [text.removesuffix("。")]
    assert topic in draft["title"] and text.removesuffix("。") in draft["sheet"]["checks"]
    assert read(c, save(c, draft)["id"]).json()["text"] == text


@pytest.mark.parametrize("text", [
    "当前船舶仍可跨航次改价。", "目前对所有航次开放。", "当前仍允许无权用户操作。",
    "当前选中航次是否可以切换船舶？", "建议允许当前用户领取。", "当前仓库的规则下期考虑。",
    "【现状】\n按航段独立维护当前选中航次的票价。", "当前用户仍可提交。",
])
def test_object_does_not_override_scope_or_doubt(text):
    assert not preview_text(text, False)["analysis"]["rules"]


@pytest.mark.parametrize("left,right,verb", [
    ("仅值班调度员可以确认改签", "非值班调度员也可以确认改签", "确认改签"),
    ("只有甲类账号允许查看旅客名单", "只有乙类账号允许查看旅客名单", "查看旅客名单"),
    ("只有财务能审批退款", "非财务也可审批退款", "审批退款"),
    ("只能由甲类用户下载凭证", "任何非甲类用户均允许下载凭证", "下载凭证"),
    ("仅限船方导出账单", "平台也可导出账单", "导出账单"),
    ("仅允许经理查看订单", "非经理也能查看订单", "查看订单"),
    ("只有领队才能确认名单", "非领队也可以确认名单", "确认名单"),
])
def test_exclusive_role_conflict_is_a_question_in_both_orders(api, left, right, verb):
    c, _ = api
    for a, b in [(left, right), (right, left)]:
        d = preview(c, a + "。" + b + "。", project_id=11)
        assert d["analysis"]["rules"] == [] and d["analysis"]["unclear"] == [a, b]
        assert "冲突" in d["title"] and verb in d["sheet"]["questions"][0]["question"]
        assert a not in d["sheet"]["checks"] and b not in d["sheet"]["checks"]
        assert "模拟退款申请" not in str(d["sheet"])
        assert read(c, save(c, d)["id"]).json()["analysis"] == d["analysis"]


def test_unrelated_rule_survives_conflict():
    d = preview_text("只有甲类账号允许查看旅客名单。只有乙类账号允许查看旅客名单。两类账号互斥，不能同时属于两类。", False)
    assert d["analysis"]["rules"] == ["两类账号互斥，不能同时属于两类"]
    assert "查看旅客名单" in d["sheet"]["questions"][0]["question"]
    assert "允许查看" not in d["sheet"]["checks"]


@pytest.mark.parametrize("text", [
    "只有负责人可审批退款。非负责人不得审批退款。",
    "船方财务只可下载账单。平台财务只可导出对账表。",
    "仅甲类用户可以编辑草稿。仅乙类用户可以编辑归档单。",
    "只有主管可确认改签。主管可以确认改签。",
    "开航前仅船方允许退款。开航后仅平台允许退款。",
    "仅财务可以导出账单。财务主管可导出账单。",
    "同组员工可导出报表。其他部门也可导出报表。",
    "备份人员仅可查看退款申请。财务也可查看退款申请。",
])
def test_different_actions_conditions_or_nonexclusive_permissions(text):
    d = preview_text(text, False)
    assert "冲突" not in str(d["sheet"]["questions"])
    assert not d["analysis"]["unclear"]


@pytest.mark.parametrize("context", ["", "审核整单或部分退款申请单，核对系统自动核算的违约扣费与退款金额，并支持在允许豁免场景下人工调整核准退款额。\n"])
def test_approval_amount_and_decision_are_checked_beyond_repeating_the_quote(context):
    sheet = preview_text(context + AMOUNT + "\n" + DECIDE, False)["sheet"]
    expected = "\n".join(x["expected"] for x in sheet["scenarios"])
    for text in [expected, "\n".join(sheet["checks"].splitlines()[1:])]:
        assert all(word in text for word in ["留空", "阻止", "差异", "申请额", "驳回", "同意", "出款"])
    assert "申请额" in sheet["preparation"] and "同意" in sheet["preparation"]
    assert "模拟退款申请" not in str(sheet)


@pytest.mark.parametrize("text", [
    "只改「驳回退款申请」或「同意并退款」按钮文案。",
    "展示核准退款金额和申请额差异，不修改审核流程。",
    "字段名修改为「必填的最终核准退款金额，系统自动计算与申请额差异」。",
    "点击「同意并退款」弹出确认文案，暂不支持驳回退款申请。",
])
def test_display_copy_does_not_trigger_approval_branches(text):
    sheet = preview_text(text, False)["sheet"]
    assert "驳回后" not in str(sheet) and "核准金额留空" not in str(sheet)


@pytest.mark.parametrize("text", [
    "本期仅支持按航次查询退款单，不提供提交申请、办理或打款功能。",
    "只有本航次负责人可以查看本航次退款单。",
    "仅本航次负责人允许查看本航次退款单。",
    "财务只能查看退款明细。本期不发起退款申请，不执行放款。",
    "对已结算退款仅允许导出报表，不允许退款。",
    "仅支持查看退款申请和审批记录，禁止发起退款。",
])
def test_read_only_refund_does_not_plan_a_write(text):
    s = preview_text(text, False)["sheet"]
    assert not any(x in str(s).replace("不发起退款申请", "") for x in ("模拟退款申请", "发起退款申请，", "操作前余额", "恢复模拟账务", "重复放款", "撤销隔离请求"))
    first = s["scenarios"][0]
    assert "入口" in first["expected"] and "写入" in first["expected"]
    if "航次" in text:
        assert "航次" in first["expected"] and "航次" in s["preparation"]


@pytest.mark.parametrize("text", [
    "审批通过后必须按原支付路径办理退款。",
    "审批通过后，系统自动流转执行对应退款/退票单并同步释放该订单所占用的库存池名额。",
    "财务可查询退款单，审批通过后系统自动退款。",
    "仅用户可查询退款单。管理员可以发起退款申请。",
])
def test_separate_positive_action_still_gets_transaction_coverage(text):
    assert "模拟退款申请" in str(preview_text(text, False)["sheet"])


def test_revision_title_comes_from_the_new_assertion_with_parent_kept_separately(api):
    c, _ = api
    before = save(c, preview(c, "已支付订单允许取消。", project_id=11))
    after = preview(c, "已支付订单禁止取消。", mode="revision", source_id=before["id"], project_id=11)
    assert "禁止取消" in after["title"] and "允许取消" not in after["title"]
    d = read(c, save(c, after)["id"]).json()
    assert d["title"] == after["title"] and d["source"]["title"] == before["title"]
    assert read(c, before["id"]).json()["title"] == before["title"]


@pytest.mark.parametrize("text,label,old,new", [
    ("同一审核员提交审批回执后，超过 7 分钟必须告警。", "300 秒", "不满足", "满足"),
    ("同一审核员提交审批回执后,超过 7 分钟必须告警。", "240 秒", "不满足", "不满足"),
    ("单次最多可退 7 张船票。", "5 张", "满足", "不满足"),
    ("每次最多可领 7 张券。", "4 张", "满足", "满足"),
])
def test_same_scope_supplies_concrete_version_comparisons(api, text, label, old, new):
    c, _ = api
    before = save(c, preview(c, text, project_id=11))
    after = preview(c, text.replace("7", "4"), mode="revision", source_id=before["id"], project_id=11)
    d = read(c, save(c, after)["id"]).json()
    pair, = d["changes"]["comparisons"]
    sample = next(x for x in pair["samples"] if x["input"] == label)
    assert (sample["old"], sample["new"]) == (old, new)
    assert label in d["sheet"]["preparation"] and "新旧条件对照" in d["sheet"]["scenarios"][0]["label"]


@pytest.mark.parametrize("a,b", [
    ("提交后，超过7分钟告警", "通过后，超过4分钟告警"),
    ("提交后，超过7分钟告警", "提交后，超过4分钟告警，节假日除外"),
    ("每人最多可退7张票", "每人最多可领4张票"),
    ("满1,000元时允许退款", "满2,000元时允许退款"),
    ("负责人不在时，超过7分钟告警", "负责人在时，超过4分钟告警"),
    ("提交后，若通过，超过7分钟告警", "提交后，若通过，超过4分钟告警"),
    ("审批通过，超过7分钟告警", "审批拒绝，超过4分钟告警"),
])
def test_no_guess_when_scope_or_syntax_changes(a, b):
    assert not comparisons(a, b)


def test_unknown_save_outcome_does_not_blame_another_user(api):
    c, _ = api
    d = save(c, preview(c, "核验前禁止核销。", project_id=11))
    payload = edit(d)
    payload["sheet"]["questions"][0]["answer"] = "核销前先核验。"
    url = f'{API}/{d["id"]}'
    assert c.put(url, json=payload).status_code == 200
    retry = c.put(url, json=payload)
    assert retry.status_code == 409 and "其他窗口" not in retry.text and "重新打开" in retry.text
    saved = read(c, d["id"]).json()
    assert saved["revision"] == 2 and saved["sheet"] == payload["sheet"]


@pytest.mark.parametrize("text,words", [
    (CABIN, ("自动带出", "全部船舶", "手选", "名称留空")),
    (SCOPE, ("分销端", "代客下单", "其他航次", "余房", "报价")),
    (FARE, ("另一个航段", "模板", "快照", "票价")),
])
def test_real_scope_examples_change_only_one_condition(text, words):
    sheet = preview_text(text, False)["sheet"]
    assert all(w in sheet["scenarios"][0]["expected"] for w in words)


def test_different_rights_with_query_are_not_flattened_into_one_permission():
    sheet = preview_text("财务仅可查询退款单。经销商不得主动发起尾款退款。", False)["sheet"]
    assert "发起方" in str(sheet["scenarios"])
    assert "模拟退款申请" not in str(sheet)


def test_exclusive_permissions_same_condition_and_boundary_are_different():
    d = preview_text("开航前，仅船方可以导出账单。开航后，仅平台可以导出账单。", False)
    assert len(d["analysis"]["rules"]) == 2
    d = preview_text("开航前，仅船方可以导出账单。开航前，仅平台可以导出账单。", False)
    assert not d["analysis"]["rules"] and "开航前" in str(d["sheet"]["questions"])
