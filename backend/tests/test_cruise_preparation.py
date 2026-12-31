"""126. 脱敏原句与合成的交错时序分开。规则、追问和可操作场景各自验证。"""
import pytest

from app.requirement import preparation, preparation_rules
from tests.test_preparation import RISK, TICKET, api, preview
from tests.test_preparation_generation import APPROVAL, REFUND, cases, create, generate
from app.models import BusinessRule, Evidence, Execution, TestCase, TestCaseVersion, TestPoint

RELEASE = "审批通过后，系统自动流转执行对应退款/退票单并同步释放该订单所占用的库存池名额。"
CHANGE = "在订单行操作列可发起改房型释放基础库存或升舱对调操作，系统自动更新库存占用并留存记录。"
SWAP = "特殊情况（航次被征用）需批量转换订单，取消旧订单、生成新订单"
SYNC = "开航当天手动同步游客实名制信息至外部系统，后续每小时自动同步一次。"
PAY = "用户下单后，系统生成订单，C端付全款、B端先付定金"
DUE = "定金超时未完成下单扣除阶梯违约金"
CAPACITY = ("保存「航次库存配置」或「维护库存池配额」时提示超配无法保存|同一房型分配到各库存池的间数之和"
            "超过了该房型的物理房量|检查并调减各池配额，确保「已分配合计 ≤ 物理容量」后重新点击保存")
CHECKIN = "切换 「待接站」 / 「已核销」 / 「全部游客」 标签，找到对应游客行点击操作列 「核销」，系统自动记录核销时间与现场经办人。"
ROOM = (
    "同一订单有两名游客甲、乙，同住一间房。换房已完成，普通房甲池的原占用已解除，阳台房乙池有一条有效占用。"
    "现在只给甲退票，乙继续出行。审批通过后，第一次提交退票请求超时，系统收到同一审批事件的重复通知。"
    "重试后第一次请求的成功回执才到。另有一张同房型、不同订单的票作为对照。请分别核对游客票、房间占用、库存池变动、退款申请和实际出款。"
)
SCOPE = "本次只验证整单全退。"
WHEN = "审批通过时释放库存池名额，不等退款到账。"
KEY = "同一审批事件重复投递只允许释放一次，按审批单号防重。"


def questions(text):
    return [q["question"] for q in preparation.preview_text(text, False)["sheet"]["questions"]]


@pytest.mark.parametrize("modifier", ["", "当前", "当前实际"])
def test_current_occupancy_is_part_of_the_object_not_a_history_marker(modifier):
    quote = f"审批通过后，释放订单{modifier}占用的库存池名额"
    groups, _ = preparation.analyze(quote + "。")
    assert groups["rules"] == [quote]
    assert preparation_rules.supported_quotes(quote + "。") == [quote]


@pytest.mark.parametrize("text", [
    "当前系统在审批前就释放名额，存在超卖风险。", "当前占用的库存池名额已满。",
    "原先审批通过后，释放订单当前占用的库存池名额。", "只改提示语为「释放订单当前占用的库存池名额」。",
    "【背景】\n审批通过后，释放订单当前实际占用的库存池名额。", "是否在审批通过时释放订单当前占用的库存池名额？",
])
def test_unconfirmed_or_historical_release_has_no_rule(text):
    assert not preparation_rules.supported_quotes(text)


def test_completed_move_is_setup_and_late_receipt_is_tested_not_promoted(api):
    result = preview(api[0], ROOM, project_id=11)
    sheet = result["sheet"]
    expectations = [x["expected"] for x in sheet["scenarios"]]
    assert not any("目标位置已满" in x for x in expectations)
    assert any(all(word in x for word in ("同房", "床位", "整间", "原池", "他单")) for x in expectations)
    assert any(all(word in x for word in ("超时", "重试", "迟到", "实际出款", "退票单")) for x in expectations)
    assert any("床位" in q["question"] for q in sheet["questions"])
    assert not any("必须释放整间" in x or "一定不释放整间" in x for x in expectations)
    assert not preparation_rules.supported_quotes(ROOM)
    assert "重试后第一次请求的成功回执才到" in result["analysis"]["unclear"]


@pytest.mark.parametrize("text", [SCOPE+WHEN+KEY, WHEN+KEY, KEY+WHEN])
def test_release_known_trigger_and_key_focus_on_unknowns(text):
    asks = questions(text)
    assert not any("释放依赖" in q or "依据哪个编号防重" in q for q in asks)
    assert any("失败" in q and ("回补" in q or "恢复" in q) for q in asks)
    assert all(not q["answer"] for q in preparation.preview_text(text, False)["sheet"]["questions"])
    assert "释放依赖" not in str(questions(RELEASE))


def test_unresolved_scope_and_other_operations_cannot_answer_release_questions():
    unknown = "退票后释放库存池名额。"
    assert "释放依赖" in str(questions(unknown))
    for other in ["【背景】\n"+KEY, "仅修改提示语为「按审批单号防重」。",
                  "支付回调按支付单号防重。", "是否按审批单号防重？", "发货按审批单号防重。"]:
        assert "编号防重" in str(questions(unknown + "\n" + other))
    for unrelated in ["退款到账时通知经办人。", "审批通过后通知财务。", "审批通过时禁止释放库存池名额。"]:
        assert "释放依赖" in str(questions(unknown + unrelated))


@pytest.mark.parametrize("early,late", [
    (WHEN, "退款到账后释放库存池名额。"),
    ("退票后审批通过时释放库存池名额。", "退票后退款到账时释放库存池名额。"),
    ("订单号「HX-A」审批通过时立即释放库存池名额。", "订单号「HX-A」退单完成后释放库存池名额。"),
])
def test_opposing_release_times_are_not_two_accepted_targets(early, late):
    for pair in ((early, late), (late, early)):
        text = "".join(pair)
        result = preparation.preview_text(text, False)
        assert not result["analysis"]["rules"]
        assert set(result["analysis"]["unclear"]) == {s.rstrip("。") for s in pair}
        assert not preparation_rules.supported_quotes(text)
        assert any("释放" in q["question"] and "审批通过" in q["question"] and not q["answer"]
                   for q in result["sheet"]["questions"])


@pytest.mark.parametrize("early,late", [
    ("订单号「HX-A」审批通过时释放库存池名额。", "订单号「HX-B」退单完成后释放库存池名额。"),
    ("整单全退审批通过时释放库存池名额。", "部分退票退款到账后释放库存池名额。"),
    ("退票审批通过后释放库存池名额。", "退票审批通过时立即释放库存池名额。"),
    ("审批通过时释放库存池名额。", "退款到账后释放库存池配额。"),
])
def test_preserve_distinct_scopes_when_comparing_release_times(early, late):
    groups, conflicts = preparation.analyze(early + late)
    assert len(groups["rules"]) == 2 and not conflicts


@pytest.mark.parametrize("separator", ["；", "; ", "；\n", ";\r\n", "； \t\n "])
def test_semicolon_does_not_hide_a_release_conflict_or_detach_the_quote(separator):
    for parts in ((WHEN[:-1], "退款到账后释放库存池名额"),
                  ("订单号「HX-A」退单完成后释放库存池名额", "订单号「HX-A」审批通过时释放库存池名额")):
        raw = separator.join(parts) + "。"
        preview = preparation.preview_text(raw, False)
        [question] = preview["sheet"]["questions"]
        assert "冲突" in question["question"] and "审批通过" in question["question"]
        assert not question["answer"] and not preview["analysis"]["rules"]
        assert all(q in raw for q in preview["analysis"]["unclear"])
        assert all(any(part in q for q in preview["analysis"]["unclear"]) for part in parts)
        assert not preparation_rules.supported_quotes(raw)
    for left, right in [
        ("订单号「HX-A」审批通过时释放库存池名额", "订单号「HX-B」退款到账后释放库存池名额"),
        ("整单全退审批通过时释放库存池名额", "部分退票退款到账后释放库存池名额"),
        ("审批通过时释放库存池名额", "退款到账后释放库存池配额"),
    ]:
        assert not preparation.analyze(left + separator + right + "。")[1]


def test_quoted_instruction_does_not_create_a_release_conflict():
    text = "仅修改提示文案为“审批通过时释放库存池名额；退款到账后释放库存池名额”。"
    assert not preparation.analyze(text)[1]


@pytest.mark.parametrize("separator", ["；", "; ", "；\n", ";\r\n"])
def test_related_operations_in_one_literal_citation_keep_the_full_verified_basis(separator):
    from app.requirement import related_checks

    raw = separator.join(q.rstrip("。") for q in (CHANGE, APPROVAL, RELEASE)) + "。"
    approved = preparation_rules.supported_quotes(raw)
    [(check, anchor)] = related_checks.for_source(raw)
    assert check.anchor == "release" and anchor in approved and RELEASE[:-1] in anchor
    if "\n" not in separator:
        assert anchor == raw[:-1]
    draft = preparation.preview_text(raw, False)
    assert [s["label"] for s in draft["sheet"]["scenarios"]].count(check.title) == 1
    assert questions(raw).count(check.question) == 1


def test_joined_actions_still_need_the_same_unique_object_and_positive_operations():
    from app.requirement import related_checks

    change = "订单号「HX-A」换房后系统自动更新库存占用"
    release = "订单号「HX-A」退票后系统自动释放库存池名额"
    joined = change + "；" + release
    [(check, quote)] = related_checks.combinations([joined])
    assert check.anchor == "release" and quote == joined
    for invalid in (change + "；" + release.replace("HX-A", "HX-B"), change + "；" + release.replace("自动释放", "不释放"),
                    "仅展示“" + joined + "”", "示例：" + joined, joined + "；" + change,
                    "仅当客户取消时：" + joined, joined + "；仅适用于旧版"):
        assert not list(related_checks.combinations([invalid]))


@pytest.mark.parametrize("pair", [(CHANGE, RELEASE), (SWAP, SYNC), (PAY, DUE), (CAPACITY, CHANGE), (TICKET, CHECKIN)])
def test_local_fallback_cannot_turn_a_joined_question_into_a_second_decided_case(pair):
    from app.casegen.preparation_cases import designs
    from app.requirement import related_checks

    text = "；".join(part.rstrip("。") for part in pair)
    [(check, quote)] = related_checks.for_source(text)
    items = designs(quote, quote, source=text)
    [item] = [item for item in items if item["title"] == check.title]
    assert item["needs_confirmation"] and item["confirmation_notes"] == [check.question]
    assert item["expected_result"] == quote
    # 其余原句可能引入了第二笔对象，不能靠局部预览把已排除的联动补回来。
    assert not any(row["title"] == check.title for row in designs(quote, quote, source=text, joint=()))


def test_ask_once_about_conflicting_times_keep_the_other_open_question(api):
    from tests.test_preparation import save

    c, _ = api
    text = WHEN + "退款到账后释放库存池名额。"
    only = preview(c, text, project_id=11)
    [conflict] = only["sheet"]["questions"]
    assert "审批通过" in conflict["question"] and "退款到账" in conflict["question"]
    assert not conflict["answer"]
    assert len(only["analysis"]["unclear"]) == 2 and not only["analysis"]["rules"]
    stored = save(c, only)
    assert stored["sheet"]["questions"] == [conflict]
    assert stored["review_status"] == "needs_review"
    extra = "接站登记是否允许代办？"
    mixed = preview(c, text + "\n" + extra, project_id=11)
    assert extra in mixed["analysis"]["unclear"]
    assert conflict in mixed["sheet"]["questions"]
    assert any("适用范围" in q["question"] or "接站" in q["question"] for q in mixed["sheet"]["questions"])


@pytest.mark.parametrize("non_action", [
    "到期后自动展示定金违约金明细。", "定金超时不扣阶梯违约金。", "只查询逾期定金和阶梯违约金历史记录。",
])
def test_reading_the_penalty_is_not_a_debit(non_action):
    from app.requirement.related_checks import combinations

    draft = preparation.preview_text(PAY + "。" + non_action, False)
    assert not list(combinations([PAY, non_action]))
    assert not any("计费任务" in item["label"] or "交错处理" in item["label"]
                   or "在适用时点前后" in item["label"] for item in draft["sheet"]["scenarios"])
    assert not any("扣收上限" in q["question"] for q in draft["sheet"]["questions"])


@pytest.mark.parametrize("key", [
    "库存释放按审批单号去重。", "同一审批通知重放仅释放一次，以审批单号防重。",
    "同一审批事件重复投递，按审批单编号去重，库存名额只允许释放一次。",
    "审批通过后，按审批单号去重，同一库存池名额只释放一次。",
])
def test_clear_key_for_release_is_not_asked_again(key):
    for text in (WHEN + key, key + WHEN):
        asks = questions(text)
        assert not any("编号防重" in q or "释放依赖" in q for q in asks)
        assert "明细" in str(asks) and "回补" in str(asks)


@pytest.mark.parametrize("alternative", [
    "库存释放不按审批单号去重。", "支付回调按审批单号去重，退票同时释放库存。",
    "仅展示库存释放按审批单号去重的提示。", "库存释放按审批单号去重还是按退票单号去重？",
    KEY+"库存释放按退票明细号去重。",
])
def test_do_not_hide_an_unresolved_key(alternative):
    assert "编号防重" in str(questions(WHEN + alternative))


def test_unknown_inventory_owner_is_a_question_not_an_assumption():
    text = CHANGE + "审批通过后，退票并释放库存池名额。"
    assert any("哪笔占用" in q or "哪个库存池" in q for q in questions(text))
    assert not any("哪个库存池" in q for q in questions(RELEASE))


@pytest.mark.parametrize("parts,limit,must_keep", [
    ((CHANGE, APPROVAL, RELEASE), 6, ("床位", "回补", "防重", "旧页", "一侧", "放款")),
    ((RISK+"。\n"+TICKET+"。", CHECKIN), 4, ("回执", "退款申请", "放款", "经办人", "标识")),
    ((SWAP, SYNC), 4, ("旧单", "起算", "恢复", "版本", "重试")),
    ((REFUND, APPROVAL, RELEASE), 6, ("尾款", "代办", "审批人", "防重", "旧页")),
    ((PAY, DUE), 3, ("完成", "档", "基数", "付款人")),
    ((CAPACITY, CHANGE), 4, ("最后一份", "冲突", "一侧", "占用")),
])
def test_one_question_per_decision_preserves_the_actual_controls(parts, limit, must_keep):
    text = "\n".join(parts)
    sheet = preparation.preview_text(text, False)["sheet"]
    asks = [q["question"] for q in sheet["questions"]]
    assert all(term in " ".join(asks) for term in must_keep)
    assert len(asks) == len(set(asks)) <= limit
    assert all(not q["answer"] for q in sheet["questions"])


def test_old_window_has_one_shared_prompt_but_preserves_different_observations():
    asks = questions(APPROVAL)
    assert sum("旧页" in q or "旧窗口" in q for q in asks) == 1
    assert "角色" in str(asks) and "原处理记录" in str(asks)
    assert all(x in str(preparation.preview_text(APPROVAL, False)["sheet"]["scenarios"])
               for x in ["已驳回", "已通过", "旧页"])


@pytest.mark.parametrize("excluded", [
    "【背景】", "【暂不实现】", "【待确认】",
])
def test_examples_are_not_instructions(excluded):
    result = preparation.preview_text(excluded + "\n" + ROOM, False)
    assert not result["analysis"]["rules"]
    assert not any("实际出款" in r["expected"] for r in result["sheet"]["scenarios"])


@pytest.mark.parametrize("parts,required,anchor", [
    ((CHANGE, APPROVAL, RELEASE), ("原池", "换房", "整单", "同房", "有效占用", "退票"), RELEASE),
    ((RISK+"。\n"+TICKET+"。", CHECKIN), ("接站", "期票", "甲票", "乙票", "退款", "回执"), TICKET),
    ((SWAP, SYNC), ("旧单", "新单", "同步", "迟到", "接收端", "批次"), SYNC),
    ((REFUND, APPROVAL, RELEASE), ("经销商", "代办", "尾款", "审批", "实际出款"), REFUND),
    ((PAY, DUE), ("定金", "到期", "全款", "已完成", "重复", "扣收"), DUE),
    ((CAPACITY, CHANGE), ("并发", "配额", "换房", "占用", "重开", "合计"), CAPACITY),
])
def test_from_original_to_reviewable_cases(api, parts, required, anchor):
    c, sessions = api
    text = "\n".join(parts)
    draft = preview(c, text, project_id=11)
    rid = create(c, text)
    assert generate(c, rid)["inserted"] == len(parts)
    with sessions() as db:
        ids = [row.id for row in db.query(TestPoint).filter_by(requirement_id=rid)]
    first = cases(c, ids)
    assert first["failed"] == first["skipped_by_status"] == 0
    assert first["inserted"] > 0
    replay = cases(c, ids)
    assert replay["inserted"] == replay["updated"] == 0
    assert replay["deferred"] == first["inserted"]
    with sessions() as db:
        items = db.query(TestCase).filter_by(requirement_id=rid).all()
        assert len(items) == db.query(TestCaseVersion).count() == first["inserted"]
        for item in items:
            assert item.version == 1 and item.status == "needs_review" and not item.locked
            rule = db.get(BusinessRule, item.rule_refs[0]["rule_id"])
            point = db.get(TestPoint, item.test_point_id)
            ev = db.get(Evidence, point.evidence[0]["evidence_id"])
            assert ev.quote == item.evidence[0]["quote"] == item.expected_result == rule.description and ev.quote in text
            assert ev.target_id == rule.id and ev.target_type == "business_rule"
        assert not db.query(Execution).count()
        assert len(set(i.name for i in items)) == len(items)
        # The companion is a proposed control. A combined scenario cannot invent a new source quote.
        matches = [i for i in items if all(t in "".join(i.steps) for t in required)]
        assert len(matches) == 1, [(i.name, i.steps) for i in items]
        match = matches[0]
        assert len(match.steps) >= 3 and match.expected_result == anchor.rstrip("。")
        assert "隔离" in "".join(match.preconditions) and match.test_data
        assert match.name in [s["label"] for s in draft["sheet"]["scenarios"]]



@pytest.mark.parametrize("parts", [
    (CHANGE, APPROVAL, RELEASE), (SWAP, SYNC), (PAY, DUE), (REFUND, APPROVAL, RELEASE),
    (RISK+"。\n"+TICKET+"。", CHECKIN), (CAPACITY, CHANGE),
    ("；".join(q.rstrip("。") for q in (CHANGE, APPROVAL, RELEASE)) + "。",),
    (CHANGE.rstrip("。") + "；" + RELEASE,),
])
def test_reviewed_exploration_stays_linked_but_is_not_proof(api, parts):
    from tests.test_design_guidance import approve, prepare, progress
    from app.requirement.related_checks import combinations

    c, sessions = api
    raw = "\n".join(parts)
    rid, points, ids = prepare(api, raw)
    [(check, anchor)] = list(combinations(preparation_rules.supported_quotes(raw)))
    with sessions() as db:
        obj = db.query(TestCase).filter_by(requirement_id=rid, name=check.title).one()
        cid = obj.id
        assert obj.reasoning_type == "unknown" and check.question in obj.quality_issues
    for pid in points:
        approve(c, "testpoints", pid)
    approve(c, "testcases", cid)
    only_risk = progress(c, rid)["source_coverage"]
    assert only_risk["covered"] == 0 and only_risk["uncovered"] == len(parts)
    stats = only_risk["checks"]
    assert stats["covered"] == 0 and stats["exploratory_reviewed"] == 1
    [reviewed] = [row for row in stats["rows"] if row["case_id"] == cid]
    assert reviewed["exploratory"] and not reviewed["outcome"]
    assert reviewed["question"] == check.question and reviewed["basis"] == anchor
    for other in ids:
        if other != cid:
            approve(c, "testcases", other)
    result = progress(c, rid, collect=True)
    current = result["source_coverage"]["checks"]
    assert current["covered"] <= current["planned"] and current["exploratory_reviewed"] >= 1
    assert [row for row in current["rows"] if row["case_id"] == cid] == [reviewed]
    assert not any(row.get("case_id") == cid for row in current.get("unmatched", []))
    [item] = [r for r in result["bundle"]["items"] if r["label"] == check.title]
    assert anchor in item["expected"] and "待确认" in item["expected"] and check.question in item["expected"]
    with sessions() as db:
        assert not db.query(Execution).count()
        db.get(TestCase, cid).stale = True
        db.commit()
    stale = progress(c, rid)["source_coverage"]["checks"]
    assert not any(row["case_id"] == cid for row in stale["rows"])


def test_collect_reuses_cross_checks_within_one_request_only(api, monkeypatch):
    from app.requirement import related_checks
    from tests.test_design_guidance import approve, prepare, progress

    c, _ = api
    raw = "\n".join((CHANGE, APPROVAL, RELEASE, PAY, DUE, SWAP, SYNC))
    seen = []
    compare = related_checks.combinations

    def watched(quotes):
        if len(quotes) > 1:
            seen.append(tuple(quotes))
        yield from compare(quotes)

    rid, points, ids = prepare(api, raw)
    for pid in points:
        approve(c, "testpoints", pid)
    for cid in ids:
        approve(c, "testcases", cid)
    monkeypatch.setattr(related_checks, "combinations", watched)
    for _ in range(2):
        seen.clear()
        result = progress(c, rid, collect=True)
        assert len(seen) == 1
        checks = result["source_coverage"]["checks"]
        linked = [r for r in checks["rows"] if r["exploratory"] and r["case_id"] in ids]
        assert len(linked) >= 3
        assert all(any(r["title"] == item["label"] and r["question"] in item["expected"]
                       for item in result["bundle"]["items"]) for r in linked)


@pytest.mark.parametrize("parts", [
    (CHANGE, APPROVAL, RELEASE), (CHANGE, APPROVAL, RELEASE, PAY, DUE, SWAP, SYNC),
    (CHANGE, APPROVAL, DUE),
])
def test_one_parse_per_batch_but_recheck_live_evidence_for_each_write(api, monkeypatch, parts):
    c, sessions = api
    raw = "\n".join(parts)
    rid = create(c, raw)
    assert generate(c, rid)["inserted"] == len(parts)
    with sessions() as db:
        ids = [p.id for p in db.query(TestPoint).filter_by(requirement_id=rid)]
    reads, verified = [], []
    supported, verify = preparation_rules.supported_quotes, preparation_rules.verified_original

    def observe(text):
        if text == raw:
            reads.append(text)
        return supported(text)

    def check(db, req):
        verified.append(req.id)
        return verify(db, req)

    monkeypatch.setattr(preparation_rules, "supported_quotes", observe)
    monkeypatch.setattr(preparation_rules, "verified_original", check)
    for dry_run in (True, False):
        reads.clear()
        verified.clear()
        stats = cases(c, ids, dry_run)
        assert stats["failed"] == stats["skipped_by_status"] == 0
        assert len(verified) >= len(parts) * (1 if dry_run else 2)
        assert len(reads) == 1
    with sessions() as db:
        assert {item.test_point_id for item in db.query(TestCase)} == set(ids)


def test_loss_of_evidence_after_local_generation_discards_the_results(api, monkeypatch):
    from app.casegen import functional

    c, sessions = api
    rid = create(c, "\n".join((CHANGE, APPROVAL, RELEASE)))
    assert generate(c, rid)["inserted"] == 3
    with sessions() as db:
        ids = [p.id for p in db.query(TestPoint)]
    original, verify = functional._local_for_point, preparation_rules.verified_original
    generated = set()

    def simulate(context, point, **opts):
        result = original(context, point, **opts)
        generated.add(point.id)
        return result

    def missing_at_commit(db, req):
        return generated != set(ids) and verify(db, req)

    monkeypatch.setattr(functional, "_local_for_point", simulate)
    monkeypatch.setattr(preparation_rules, "verified_original", missing_at_commit)
    stats = cases(c, ids)
    assert generated == set(ids)
    assert stats["failed"] == len(ids) and stats["inserted"] == stats["updated"] == 0
    assert {row["error_code"] for row in stats["errors"]} == {"source_changed"}
    with sessions() as db:
        assert db.query(TestCase).count() == db.query(TestCaseVersion).count() == 0
