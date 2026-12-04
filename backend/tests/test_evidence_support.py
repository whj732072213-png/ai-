"""A3 证据语义支持度 · 确定性共现单测（观测指标，不改变资产状态）。"""
from types import SimpleNamespace

from app.quality.evidence_support import classify, dice_score, evaluate_rules


def test_dice_score_overlap_levels():
    high = dice_score("请假需提前一天提交", "请假需提前一天提交申请")
    low = dice_score("请假需提前一天提交", "员工可自行修改银行卡号")
    assert high > 0.6
    assert low < 0.1
    assert dice_score("", "任意内容") == 0.0
    assert dice_score("规则文本", "") == 0.0


def test_classify_thresholds():
    assert classify(0.5, True) == "supported"
    assert classify(0.35, True) == "supported"
    assert classify(0.2, True) == "partial"
    assert classify(0.0, True) == "unsupported"
    assert classify(None, False) == "no_evidence"


def test_evaluate_rules_statuses_and_no_total_key():
    rules = [
        SimpleNamespace(id=1, requirement_id=10, name="请假需提前一天提交", description="请假必须提前一天提交"),
        SimpleNamespace(id=2, requirement_id=10, name="加班需审批", description="加班必须经过审批"),
        SimpleNamespace(id=3, requirement_id=11, name="无证据规则", description="没有任何证据引文"),
    ]
    quotes = {
        10: ["请假需提前一天提交申请，否则无法保存"],
        11: [],
    }
    result = evaluate_rules(rules, quotes)
    assert result["rules_total"] == 3
    assert result["supported"] == 1
    assert result["unsupported"] == 1
    assert result["no_evidence"] == 1
    assert result["with_evidence"] == 2
    assert "total" not in result, "观测指标不得带 total 键污染总数聚合"
    by_id = {item["rule_id"]: item for item in result["items"]}
    assert by_id[1]["status"] == "supported"
    assert by_id[2]["status"] == "unsupported"
    assert by_id[3]["status"] == "no_evidence"
    assert by_id[3]["score"] is None


def test_evaluate_rules_item_cap():
    rules = [SimpleNamespace(id=index, requirement_id=1, name=f"规则{index}", description="x") for index in range(10)]
    result = evaluate_rules(rules, {1: ["无关引文"]}, items_cap=5)
    assert len(result["items"]) == 5
    assert result["truncated"] is True


def test_evaluate_rules_metric_scope_naming():
    # P2-01：指标命名必须明确是「证据文本匹配度观测」，不得表述为语义正确性评分
    rules = [SimpleNamespace(id=1, requirement_id=10, name="请假需提前一天提交", description="请假必须提前一天提交")]
    result = evaluate_rules(rules, {10: ["请假需提前一天提交申请"]})
    assert result.get("title"), "观测分节必须带显示名"
    assert "匹配" in result["title"] or "相似" in result["title"], "命名必须是文本匹配度口径"
    assert "语义正确" not in result["title"]
    assert "文本匹配度" in result["note"]
    assert "不代表规则语义正确性评分" in result["note"], "note 必须声明不等于语义正确性评分"
    assert result.get("limitation"), "必须说明指标局限"
