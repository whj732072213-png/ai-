"""先锁定真实错误。确认实际对象、落库结果和行号，不从未说明的重复范围或前端表现猜实现。"""
import re

import pytest

from app.casegen.preparation_cases import structured_plan
from app.requirement.preparation import preview_text
from app.requirement.preparation_rules import review_source
from app.requirement.semantic_review import quote_preserves_scope
from tests.test_design_depth import approve_all
from tests.test_design_guidance import prepare, progress
from tests.test_preparation import api

EDIT = "订单发货前允许修改收货地址，发货后禁止修改"
STALE = "提交页面打开后若订单变为已发货，保存时也要拦截"
IMPORT = "导入学员名单时，手机号重复的行不入库，其他有效行照常导入"
ERRORS = "结果中必须列出失败行号"
ATOMIC = "导入学员名单时，手机号重复则整批回滚，其他有效行也不入库"


def examples(text):
    draft = preview_text(text, False, with_actions=True)
    result = draft["action_preview"]
    assert result["planned"] and not result["unmapped"] and not result["pending"]
    assert len(draft["analysis"]["rules"]) == 1
    assert all(row["basis"] == text.rstrip("。") and row["line"] == 1 for row in result["rows"])
    assert not result["exploratory"]
    return result["rows"]


@pytest.mark.parametrize(
    "story,target,event,field",
    [
        (EDIT + "。" + STALE, "订单", "发货", "收货地址"),
        ("工单关闭前可以修改服务时间，关闭后不允许修改。编辑页面打开后如果工单变为已关闭，提交时也必须阻止", "工单", "关闭", "服务时间"),
        ("预约确认前允许修改到访人数，确认后禁止修改。详情页打开后若预约变为已确认，保存时也要拦截", "预约", "确认", "到访人数"),
        ("合同签署前可变更联系人，签署后不可变更。\n编辑页打开后如果合同变为已签署，保存时必须拒绝", "合同", "签署", "联系人"),
    ],
)
def test_edit_rechecked_against_the_same_business_record(story, target, event, field):
    rows = examples(story + "。")
    assert len(rows) == 3 and len({r["title"] for r in rows}) == 3
    assert [r["data"]["能否修改"] for r in rows] == [True, False, False]
    for row in rows:
        info = row["data"]
        assert info["对象"] == target and info["字段"] == field
        assert info["原值"] != info["新值"]
        assert event in row["outcome"] and field in row["outcome"]
        assert "编号" in str(row["steps"]) and "对照" in str(row["steps"])
        assert "原值" in row["outcome"] if not info["能否修改"] else "新值" in row["outcome"]
    last = rows[-1]
    assert "旧" in last["title"] and last["data"]["窗口数"] >= 2
    steps = "".join(last["steps"])
    assert steps.index("窗口甲") < steps.index("窗口乙") < steps.rindex("窗口甲")
    assert "不刷新" in steps and "回查" in steps and "状态" in last["outcome"]
    assert all(v not in str(rows) for v in ("弹窗内容", "403", "409", "具体错误码为"))


@pytest.mark.parametrize(
    "obj,key,verb,rest",
    [
        ("学员名单", "手机号", "不入库", "其他有效行照常导入"),
        ("员工清单", "工号", "不入库", "其余有效行正常导入"),
        ("商品列表", "商品编码", "跳过", "其他有效行继续导入"),
        ("访客清单", "证件号", "不入库", "其他有效行照常导入"),
        ("物料清单", "物料编码", "不入库", "其他有效行照常导入"),
        ("图书目录", "书号", "不写入", "其他有效行正常导入"),
    ],
)
def test_mixed_rows_keep_both_good_rows_and_diagnose_both_errors(obj, key, verb, rest):
    text = f"导入{obj}时，{key}重复的行{verb}，{rest}。结果中需列出失败行号"
    rows = examples(text)
    assert len(rows) == 3
    for row in rows:
        data = row["data"]
        assert data["清单"] == obj and data["判重字段"] == key
        assert data["有效数据行"] == [1, 3] and data["重复数据行"] == [2, 4]
        assert "批次" in str(row["steps"]) and "隔离" in row["setup"]
        assert "现场合成" in row["setup"] and key not in data
        assert not re.search(r"\d{11}", str(row))
    outcomes = "".join(r["outcome"] for r in rows)
    for s in ("第 1、3", "第 2、4", "写入", "不得", "行号", "漏报", "错报"):
        assert s in outcomes
    assert "表头" in str(rows) and "存量" in str(rows)
    assert any("表头" in row["question"] for row in rows)
    assert all("必须计入表头" not in row["outcome"] for row in rows)


def test_reverse_whole_batch_and_dont_leak_row_numbers():
    rows = examples(ATOMIC + "。" + ERRORS)
    assert all("写入成功" not in r["outcome"] for r in rows)
    assert any("整批" in r["outcome"] and "第 1、3" in r["outcome"] for r in rows)
    hidden = examples(IMPORT + "。结果中禁止列出失败行号")
    assert any("不得" in r["outcome"] and "行号" in r["outcome"] for r in hidden)
    assert all("应列出" not in r["outcome"] for r in hidden)


@pytest.mark.parametrize("text,total", [(EDIT, 2), ("报名审核前可修改参会人，审核后禁止修改", 2), (IMPORT, 2)])
def test_never_add_unsupported_ui_or_file_requirements(text, total):
    rows = examples(text)
    assert len(rows) == total
    assert all("窗口乙" not in str(r) and "失败行号" not in r["outcome"] for r in rows)


@pytest.mark.parametrize("left,right", [(EDIT, STALE), (IMPORT, ERRORS)])
def test_no_historical_partial_quote_for_a_joined_check(left, right):
    raw = left + "。\n" + right + "。"
    assert quote_preserves_scope(raw, raw[:-1])
    assert not quote_preserves_scope(raw, left)
    assert not quote_preserves_scope(raw, right)
    assert not any("旧" in e.title or "行号" in e.outcome for e in structured_plan(left).items)


@pytest.mark.parametrize(
    "base,tail",
    [
        (EDIT, STALE.replace("订单", "退货单")),
        (EDIT, STALE.replace("发货", "取消")),
        (EDIT, STALE.replace("也要", "是否要") + "？"),
        (EDIT, STALE + "，但自提订单例外"),
        (EDIT, "但合作方订单例外"),
        (EDIT, STALE.replace("也要拦截", "不要拦截")),
        (IMPORT, "结果中是否需要列出失败行号？"),
        (IMPORT, "退款结果中必须列出失败行号"),
        (IMPORT, "结果中必须列出失败行号，但管理员例外"),
        (IMPORT, "但新用户除外"),
    ],
)
def test_uncertain_or_unrelated_qualification_cannot_authorize_a_joined_conclusion(base, tail):
    src = base + "。" + tail
    review = review_source(src)
    assert review.pending or any(structured_plan(q, src).unmapped for q in review.eligible)
    for q in review.eligible:
        assert all("旧页" not in r.title and "行号" not in r.outcome for r in structured_plan(q, src).items)


@pytest.mark.parametrize("prefix", ["旧版：", "示例：", "本期不做：", "待确认：", "历史版本：\n", "例如："])
@pytest.mark.parametrize("story", [EDIT + "。" + STALE, IMPORT + "。" + ERRORS])
def test_excluded_never_yields_a_conclusion(prefix, story):
    raw = prefix + story + "。"
    assert not any(structured_plan(q, raw).items for q in review_source(raw).eligible)


@pytest.mark.parametrize(
    "text",
    [
        "订单发货前不允许修改收货地址，发货后禁止修改",
        "订单发货前允许修改收货地址，关闭后禁止修改",
        "订单发货前允许修改收货地址，发货后仍允许修改",
        "仅内部订单发货前允许修改收货地址，发货后禁止修改",
        "导入学员名单时，手机号不重复的行不入库，其他有效行照常导入",
        "导入学员名单时，手机号重复的行入库，其他有效行照常导入",
        "导入学员名单时，手机号重复的行不入库，其他行照常导入",
        "导入学员名单时，手机号重复的行不入库，其他有效行是否导入",
    ],
)
def test_no_inverse_or_incomplete_rule_is_converted_into_a_supported_write(text):
    assert not any("能否修改" in r.data or "判重字段" in r.data for r in structured_plan(text).items)


@pytest.mark.parametrize(
    "raw",
    [
        IMPORT + "。" + ATOMIC,
        IMPORT + "。" + ERRORS + "。" + IMPORT + "。结果中禁止列出失败行号",
    ],
)
def test_same_condition_incompatible_results_are_held(raw):
    review = review_source(raw)
    assert review.conflicts and not review.eligible


@pytest.mark.parametrize("raw", [EDIT + "。" + STALE, IMPORT + "。" + ERRORS])
def test_saved_point_and_cases_keep_every_condition_and_detail(api, raw):
    rid, points, ids = prepare(api, raw + "。")
    assert len(points) == 1 and len(ids) == 3
    approve_all(api[0], points, ids)
    report = progress(api[0], rid, collect=True)
    checks = report["source_coverage"]["checks"]
    assert checks["covered"] == checks["planned"] == 3 and checks["unmapped"] == 0
    assert len(report["bundle"]["items"]) == 3
    assert all(c["basis"] == raw for c in checks["rows"])
