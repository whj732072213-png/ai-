"""保持完整限定的并列要求。改标点后逐条检查证据、步骤、判定和覆盖，不按用例总量验收。"""
import pytest

from app.casegen.preparation_cases import structured_plan
from app.casegen.scenario import JUDGEMENT, QUESTION
from app.models import BusinessRule, Execution, TestCase
from app.requirement.preparation import preview_text
from app.requirement.preparation_rules import review_source
from app.requirement.semantic_review import classify_clauses, quote_preserves_scope
from tests.test_design_calculation_inputs import DAILY, LEAVE, OVERTIME
from tests.test_design_checkout import DEFAULT, ID, MONEY, REASONS, VERIFY
from tests.test_design_depth import approve_all
from tests.test_design_guidance import prepare, progress
from tests.test_design_interaction_contracts import LIMIT, LOADING, MODES
from tests.test_design_service_contracts import EXAMPLES, PRE, RETRY, THRESHOLD, TIMEOUT
from tests.test_design_text_contracts import COUNT, ERR, FLOW, LANG, METER, MODE, POST, TRUE
from tests.test_preparation import api

MIXED = LOADING.replace("正在生成摘要", "正在生成；请稍候")
PAIRS = [
    (LANG, TIMEOUT),
    (PRE, TIMEOUT),
    (LANG, COUNT),
    (MODES, LOADING),
    (LOADING, MODES),
    (POST, ERR),
    (ERR, TRUE),
    (TRUE, METER),
    (MODE, FLOW),
    (COUNT, PRE),
    (LIMIT, EXAMPLES),
    (MIXED, COUNT),
    (MODE, RETRY),
    (LEAVE, TIMEOUT),
    (DAILY, COUNT),
    (MONEY, DEFAULT),
    (DEFAULT, ID),
    (VERIFY, TIMEOUT),
    (REASONS, MONEY),
    (POST, LIMIT, TRUE, LOADING, EXAMPLES, COUNT),
]


def view(text):
    return preview_text(text, False, with_actions=True)["action_preview"]


@pytest.mark.parametrize("joiner", ["；", ";", " ；\t"])
@pytest.mark.parametrize("parts", PAIRS, ids=[f"group_{i+1}" for i in range(len(PAIRS))])
def test_replacing_full_stop_preserves_every_action_and_every_citation(parts, joiner):
    baseline = view("。".join(parts) + "。")
    assert baseline["planned"] and baseline["eligible"] == len(parts)
    raw = joiner.join(parts) + "。"
    assert view(raw) == baseline
    state = review_source(raw)
    assert state.eligible == list(parts) and not state.pending
    assert all(quote_preserves_scope(raw, q) for q in parts)
    clauses = classify_clauses(raw)
    assert [c["quote"] for c in clauses] == list(parts)
    assert all(c["kind"] == "target" and raw[c["start"] : c["end"]] == c["quote"] for c in clauses)


@pytest.mark.parametrize("parts", [*PAIRS[:4], (MIXED, EXAMPLES, TIMEOUT), (MONEY, DEFAULT), (DAILY, COUNT)])
def test_preview_real_generation_and_covered_input_signatures_are_identical(api, parts):
    text = "本期需求：\n" + "； ".join(parts) + "。"
    d = view(text)
    c, sessions = api
    rid, pts, ids = prepare(api, text)
    assert len(pts) == len(parts) and len(ids) == len(d["rows"]) > 0
    with sessions() as db:
        assert not db.query(Execution).count()
        assert [r.description for r in db.query(BusinessRule).order_by(BusinessRule.id)] == list(parts)
        for row, case in zip(d["rows"], db.query(TestCase).order_by(TestCase.id)):
            assert case.status == "needs_review"
            assert case.expected_result == case.evidence[0]["quote"] in parts
            assert row["basis"] in case.expected_result and row["line"] == 2
            assert case.name == row["title"] and case.test_data == row["data"]
            assert case.preconditions == [row["setup"]]
            steps = list(row["steps"])
            if row["outcome"]:
                steps.append(JUDGEMENT + row["outcome"])
            if row["question"]:
                steps.append(QUESTION + row["question"])
            assert case.steps == steps
    approve_all(c, pts, ids)
    report = progress(c, rid, collect=True)
    summary = report["source_coverage"]
    checks = summary["checks"]
    assert summary["eligible"] == summary["covered"] == len(parts)
    assert checks["planned"] == checks["covered"] == d["planned"]
    assert checks["exploratory"] == checks["exploratory_reviewed"] == d["exploratory"]
    assert not (checks["unmatched_cases"] or checks["unmapped"])
    assert [r["case_id"] for r in checks["rows"]] == ids
    assert [r["basis"] for r in checks["rows"]] == [r["basis"] for r in d["rows"]]
    assert len(report["bundle"]["items"]) == len(ids)


@pytest.mark.parametrize("raw", [LOADING, MIXED, VERIFY, EXAMPLES, TRUE, LIMIT, METER, DEFAULT, LEAVE, OVERTIME])
def test_a_compound_rule_keeps_all_of_its_conditions_and_internal_semicolons(raw):
    assert review_source(raw + "。").eligible == [raw]
    assert structured_plan(raw, raw).items


@pytest.mark.parametrize(
    "raw",
    [
        "若用户已授权，" + LANG + "；" + TIMEOUT,
        "如果审核成功：\n" + LANG + "；" + TIMEOUT,
        "只有审核通过时，" + LANG + "；" + TIMEOUT,
        "当用户是会员时，" + LANG + "；" + TIMEOUT,
        "之前不要求" + LANG + "；" + TIMEOUT,
        "并非要求" + LANG + "；" + TIMEOUT,
        "下期计划：\n" + LANG + "；" + TIMEOUT,
        "示例：" + LANG + "；" + TIMEOUT,
        "禁止以下行为：" + PRE + "；" + TIMEOUT,
        "文案须为“" + LANG + "；" + TIMEOUT + "”",
        LANG + "；" + TIMEOUT + "；但内测用户除外",
        LANG + "；" + TIMEOUT + "。但仅限会员。",
        LANG + "；" + TIMEOUT + "，下一期生效",
        LANG + "；" + TIMEOUT + "（暂定）",
        LANG + "；" + TIMEOUT + "；以下期通知为准",
        LANG + "；仅限会员：" + TIMEOUT,
        LANG + "；；" + TIMEOUT,
        "“" + LANG + "；" + TIMEOUT,
        LANG + "；" + TIMEOUT + "）",
        "提示（" + LANG + "；" + TIMEOUT + "）",
        "未确定是否需要" + LANG + "；" + TIMEOUT,
        LANG + "；" + TIMEOUT + "？",
        LANG + "；" + TIMEOUT + "是否也适用于其他用户？",
    ],
)
def test_dangling_condition_qualifier_quote_and_uncertainty_cannot_expose_an_inner_contract(raw):
    state = review_source(raw)
    assert not {LANG, PRE, TIMEOUT}.intersection(state.eligible)
    assert not view(raw)["rows"]


@pytest.mark.parametrize(
    "left,right",
    [
        (TIMEOUT, TIMEOUT.replace("15 秒", "20 秒")),
        (MODE, MODE.replace("按 brief", "按 point")),
        (LOADING, MIXED),
        (LIMIT, LIMIT.replace("5000", "12")),
        (DEFAULT, DEFAULT.replace("90 天", "30 天")),
    ],
)
@pytest.mark.parametrize("joiner", ["；", ";"])
def test_mixed_conflict_and_unrelated_rule_keep_the_same_scope(left, right, joiner):
    for raw in [left + joiner + right + joiner + LANG, left + joiner + LANG + "。" + right]:
        state = review_source(raw)
        assert state.eligible == [LANG] and state.conflicts and set(state.pending) == {left, right}
        assert view(raw)["rows"] == view(LANG)["rows"]


def test_duplicate_does_not_prove_which_occurrence_but_unrelated_unique_rule_survives():
    raw = LANG + "；" + TIMEOUT + "；" + LANG
    assert review_source(raw).eligible == [TIMEOUT]
    assert view(raw)["rows"] == view(TIMEOUT)["rows"]


@pytest.mark.parametrize("raw", [RETRY + "；" + COUNT, THRESHOLD + "；" + TIMEOUT, TIMEOUT + "；" + THRESHOLD])
def test_scope_introducer_and_unresolved_threshold_are_not_forced_apart(raw):
    q = review_source(raw).eligible
    assert q == [] or q == [raw]


@pytest.mark.parametrize(
    "suffix",
    [
        "但仅限会员",
        "以上只限试用企业",
        "仅限企业用户",
        "但不适用于临时用户",
        "上述规则仅对新订单生效",
        "仅适用于个人用户",
        "该规则仅适用于国内用户",
        "以上规则只对会员开放",
    ],
)
@pytest.mark.parametrize("separator", ["。", "。\n", "；"])
def test_applicability_on_next_line_cannot_be_detached_from_group(suffix, separator):
    for body in [TIMEOUT, PRE + "；" + TIMEOUT]:
        raw = body + separator + suffix + "。"
        assert not view(raw)["rows"]
        assert not quote_preserves_scope(raw, TIMEOUT)
        assert not quote_preserves_scope(raw, body)
        assert not {PRE, TIMEOUT}.intersection(review_source(raw).eligible)


@pytest.mark.parametrize(
    "raw",
    [
        "若已验证手机号，" + LANG + "；" + TIMEOUT,
        "仅当邮箱已绑定：" + LANG + "；" + TIMEOUT,
        "未要求" + LANG + "；" + TIMEOUT,
        "必须显示“" + LANG + "；" + TIMEOUT + "；" + COUNT + "”",
        "禁止以下操作：" + LANG + "；" + TIMEOUT,
        "并非要求" + LANG + "；" + TIMEOUT,
        "下个版本新增" + LANG + "；" + TIMEOUT,
        LANG + "；" + TIMEOUT + "；但不适用于试用账户",
        LANG + "；" + TIMEOUT + "；以后续通知为准",
        LANG + "；" + TIMEOUT + "；本次暂不生效",
        "未确定是否需要" + LANG + "；" + TIMEOUT,
        "示例（" + LANG + "；" + TIMEOUT + "；内容）",
    ],
)
def test_pasted_or_historical_inner_quote_does_not_bypass_a_group_restriction(raw):
    assert not quote_preserves_scope(raw, TIMEOUT)
    assert not structured_plan(raw, raw).items


@pytest.mark.parametrize(
    "first,second",
    [
        (TIMEOUT, TIMEOUT.replace("15 秒", "20 秒")),
        (LOADING, MIXED),
        (DEFAULT, DEFAULT.replace("90", "10")),
        (MODE, MODE.replace("按 brief", "按 point")),
    ],
)
def test_combined_old_evidence_cannot_treat_a_conflict_as_one_valid_claim(first, second):
    from app.requirement.semantic_review import assess_expectation

    raw = first + "；" + second
    assert not assess_expectation(raw, raw, raw)["eligible"]
    assert not structured_plan(raw, raw).items


def test_old_approved_complete_group_keeps_its_exact_evidence_review_and_progress(api, monkeypatch):
    from app.requirement import preparation
    from app.models import Requirement
    from tests.test_preparation_generation import create, generate, cases
    from app.models import TestPoint

    c, sessions = api
    raw = MODE + "；" + PRE
    with monkeypatch.context() as old:
        old.setattr(preparation, "independent_parts", lambda _: ())
        rid = create(c, raw + "。")
    with sessions() as db:
        original = db.get(Requirement, rid).meta
        assert original["preparation"]["analysis"]["rules"] == [raw]
        assert db.query(BusinessRule).one().description == raw
    assert review_source(raw).eligible == [MODE, PRE]
    assert generate(c, rid)["inserted"] == 1
    with sessions() as db:
        pids = [db.query(TestPoint).one().id]
    assert cases(c, pids)["inserted"] == len(view(raw)["rows"])
    with sessions() as db:
        assert {r.expected_result for r in db.query(TestCase)} == {raw}
        ids = [r.id for r in db.query(TestCase)]
    approve_all(c, pids, ids)
    status = progress(c, rid, collect=True)["source_coverage"]
    assert status["eligible"] == status["covered"] == 1
    assert status["checks"]["covered"] == view(raw)["planned"]
    assert not status["checks"]["unmatched_cases"]
    with sessions() as db:
        assert db.get(Requirement, rid).meta == original
        assert db.query(BusinessRule).one().description == raw
        assert not db.query(Execution).count()


def test_independent_later_permission_and_quoted_label_do_not_change_the_current_rule():
    raw = TIMEOUT + "。仅限店长可导出订单。"
    assert TIMEOUT in review_source(raw).eligible and quote_preserves_scope(raw, TIMEOUT)
    wording = LOADING.replace("正在生成摘要", "审核中；但仅限会员")
    assert view(MODES + "；" + wording) == view(MODES + "。" + wording)


@pytest.mark.parametrize("parts", PAIRS[:5] + [(PRE, TIMEOUT, COUNT, MIXED), (TRUE, EXAMPLES, LIMIT)])
@pytest.mark.parametrize("joiner", ["；\n", ";\r\n", "； \t\n  ", " \t; \r\n\t"])
@pytest.mark.parametrize("ending", ["。", "；"])
def test_pasted_list_with_semicolons_at_line_ends_preserves_original_line_numbers(parts, joiner, ending):
    canonical = view("。\n".join(parts) + "。")
    raw = joiner.join(parts) + ending
    assert view(raw) == canonical
    assert review_source(raw).eligible == list(parts)
    assert all(quote_preserves_scope(raw, q) for q in parts)
    clauses = classify_clauses(raw)
    assert [c["quote"] for c in clauses] == list(parts)
    assert all(raw[c["start"] : c["end"]] == c["quote"] for c in clauses)


@pytest.mark.parametrize("parts", PAIRS[:4])
@pytest.mark.parametrize("joiner", ["；\n", ";\r\n"])
def test_pasted_list_evidence_and_coverage_lines_survive_save_approval_and_collection(api, parts, joiner):
    raw = "本期需求：\n" + joiner.join(parts) + "。"
    draft = view(raw)
    assert draft == view("本期需求：\n" + "。\n".join(parts) + "。")
    assert {r["line"] for r in draft["rows"]} == {2, 3}
    c, sessions = api
    rid, pts, ids = prepare(api, raw)
    assert len(pts) == len(parts) and len(ids) == len(draft["rows"])
    with sessions() as db:
        assert [rule.description for rule in db.query(BusinessRule).order_by(BusinessRule.id)] == list(parts)
        assert {case.expected_result for case in db.query(TestCase)} == set(parts)
    approve_all(c, pts, ids)
    status = progress(c, rid, collect=True)
    checks = status["source_coverage"]["checks"]
    assert checks["covered"] == draft["planned"] and checks["exploratory_reviewed"] == draft["exploratory"]
    assert [(r["line"], r["basis"]) for r in checks["rows"]] == [(r["line"], r["basis"]) for r in draft["rows"]]
    assert [r["case_id"] for r in checks["rows"]] == ids
    assert len(status["bundle"]["items"]) == len(ids)


@pytest.mark.parametrize("joiner", ["；\n", ";\r\n"])
@pytest.mark.parametrize("raw", [LOADING, TRUE, EXAMPLES, METER, LEAVE, DEFAULT, VERIFY, LIMIT])
def test_wrapped_compound_rule_retains_literal_separator_and_dependent_effects(raw, joiner):
    wrapped = raw.replace("；", joiner)
    assert review_source(wrapped).eligible == [wrapped]
    rows = view(wrapped)["rows"]
    assert len(rows) == len(view(raw)["rows"]) > 0
    for row in rows:
        assert row["basis"] in wrapped
        assert row["line"] == 1 + wrapped[: wrapped.index(row["basis"])].count("\n")


@pytest.mark.parametrize("joiner", ["；\n", ";\r\n"])
@pytest.mark.parametrize(
    "raw",
    [
        "若当前用户已付费，" + LANG + "；" + TIMEOUT,
        "仅当用户获准：\n" + LANG + "；" + TIMEOUT,
        "以下规则不适用：" + LANG + "；" + TIMEOUT,
        "示例：\n" + LANG + "；" + TIMEOUT,
        "旧版：\n" + LANG + "；" + TIMEOUT,
        LANG + "；" + TIMEOUT + "。但仅限会员",
        LANG + "；" + TIMEOUT + "；但仅限会员",
        LANG + "；" + TIMEOUT + "；下一期生效",
        "提示“" + LANG + "；" + TIMEOUT + "；仅示例”",
        "示例（" + LANG + "；" + TIMEOUT + "；仅供展示）",
        "暂时不要求" + LANG + "；" + TIMEOUT,
    ],
)
def test_newline_after_semicolon_cannot_end_a_qualifier_exception_heading_or_literal(raw, joiner):
    wrapped = raw.replace("；", joiner)
    assert not {LANG, TIMEOUT}.intersection(review_source(wrapped).eligible)
    assert not view(wrapped)["rows"]


def test_semicolon_terminator_does_not_merge_separate_headings():
    raw = "本期需求：\n" + TIMEOUT + "；\n【背景】\n" + LANG + "；\n【本期需求】\n" + COUNT + "。"
    assert review_source(raw).eligible == [TIMEOUT, COUNT]
    assert {row["line"] for row in view(raw)["rows"]} == {2, 6}


@pytest.mark.parametrize("joiner", ["；", ";\r\n", "； \n "])
@pytest.mark.parametrize(
    "parts",
    [
        (LANG, THRESHOLD),
        (THRESHOLD, PRE),
        (TIMEOUT, THRESHOLD),
        (RETRY, PRE),
        (RETRY, MODE),
    ],
)
def test_semicolon_reflow_cannot_create_or_drop_the_scope_of_a_reference_or_conditional(parts, joiner):
    body = joiner.join(parts)
    review = review_source(body)
    assert not review.eligible and review.pending == [body]
    assert not view(body)["rows"] and not structured_plan(body, body).items
    assert all(not quote_preserves_scope(body, p) for p in parts)


@pytest.mark.parametrize(
    "message",
    [
        "正在生成。请不要关闭；这可能需要一分钟",
        "正在处理；你是否要离开？",
        "当前排队中；请稍等！",
        "示例；待确认。",
        "正在处理；请稍候。不要关闭",
        "请耐心等待！正在生成",
    ],
)
@pytest.mark.parametrize("joiner", ["；", ";\r\n"])
def test_punctuation_and_question_words_in_a_required_literal_are_not_a_new_clause(message, joiner):
    wording = LOADING.replace("正在生成摘要", message)
    for parts in ((MODES, wording), (wording, PRE)):
        raw = joiner.join(parts)
        assert review_source(raw).eligible == list(parts)
        assert all(quote_preserves_scope(raw, q) for q in parts)
        rows = view(raw)["rows"]
        assert any(message in r["outcome"] and r["basis"] == wording for r in rows)
        assert len(rows) == len(view(LOADING)["rows"]) + len(view(PRE if parts[1] == PRE else MODES)["rows"])


@pytest.mark.parametrize(
    "left,right",
    [
        (TIMEOUT, TIMEOUT.replace("15 秒", "20 秒")),
        (LOADING, MIXED),
        (DEFAULT, DEFAULT.replace("90", "7")),
    ],
)
def test_legacy_snapshot_cannot_add_back_a_conflict_or_a_part_of_another_rule(left, right):
    from app.models import Requirement
    from app.requirement.preparation_rules import saved_quotes

    text = left + "；" + MODE + "；" + right + "。" + LANG
    req = Requirement(
        description=text,
        meta={
            "preparation": {
                "analysis": {
                    "rules": [
                        left + "；" + MODE,
                        left + "；" + MODE + "；" + right,
                        MODE + "；" + LANG,
                    ]
                }
            }
        },
    )
    assert saved_quotes(req) == [MODE, LANG]


def test_unknown_control_words_in_the_claim_outside_quotes_can_never_be_masked():
    for text in ("建议" + MIXED, MIXED + "，暂定", MIXED + "，待确认", "示例：" + MIXED):
        assert not review_source(text).eligible


def test_literal_cannot_invent_a_numeric_conflict_or_hide_a_real_message_change(api):
    text = LOADING.replace("正在生成摘要", "待确认；最大 5 分钟。请问要退出吗？")
    raw = text + "；\n" + TIMEOUT
    assert review_source(raw).eligible == [text, TIMEOUT]
    _, pids, cids = prepare(api, raw)
    assert len(pids) == 2 and len(cids) == len(view(raw)["rows"])
    with api[1]() as db:
        assert {r.expected_result for r in db.query(TestCase)} == {text, TIMEOUT}
    approve_all(api[0], pids, cids)
    changed = text + "；" + text.replace("最大 5", "最大 6")
    assert not review_source(changed).eligible and review_source(changed).conflicts


@pytest.mark.parametrize("kind", ["current", "clarify", "inferred"])
def test_prior_human_restriction_on_a_subclause_survives_regrouping(api, monkeypatch, kind):
    from app.requirement import semantic_review
    from app.models import Requirement, TestPoint
    from tests.test_preparation_generation import create, generate

    c, sessions = api
    text = METER + "；" + LANG + "。"
    # 旧版以每一个分号为父证据的分类边界，审核人在重复计费条款上保留意见。
    with monkeypatch.context() as old:
        old.setattr(semantic_review, "independent_parts", lambda _: ())
        rid = create(c, text)
        with sessions() as db:
            req = db.get(Requirement, rid)
            source = req.meta["semantic_review"]["source_classifications"][0]
            pos = text.index("同一请求重复提交")
            assert any(r["start"] == pos for r in source["clauses"])
            payload = {
                "document_version_id": req.document_version_id,
                "evidence_id": source["evidence_id"],
                "clause_start": pos,
                "kind": kind,
                "reason": "旧单原文仍需核实计费，不得自动用于判定",
            }
        response = c.post(f"/api/requirements/{rid}/semantic-classification", json=payload)
        assert response.status_code == 200, response.text
    assert pos not in {r["start"] for r in classify_clauses(text)}
    generate(c, rid)
    with sessions() as db:
        assert [p.expected_behavior for p in db.query(TestPoint)] == [LANG]
        assert response.json() in db.get(Requirement, rid).meta["semantic_review"]["manual_classifications"].values()
        assert not db.query(Execution).count()


def test_reviewed_source_restriction_preserves_substring_scope_after_recombination(api):
    from app.models import Requirement, TestPoint
    from tests.test_preparation_generation import create, generate

    c, sessions = api
    rid = create(c, LANG + "；" + LOADING + "。")
    with sessions() as db:
        req = db.get(Requirement, rid)
        entry = req.meta["semantic_review"]["source_classifications"][0]
        assert [r["quote"] for r in entry["clauses"]] == [LANG, LOADING]
        edit = {
            "evidence_id": entry["evidence_id"],
            "document_version_id": req.document_version_id,
            "clause_start": entry["clauses"][1]["start"],
            "kind": "current",
            "reason": "加载方式仅为现状",
        }
    assert c.post(f"/api/requirements/{rid}/semantic-classification", json=edit).status_code == 200
    generate(c, rid)
    with sessions() as db:
        assert [p.expected_behavior for p in db.query(TestPoint)] == [LANG]


@pytest.mark.parametrize("first,second", [("current", "target"), ("target", "clarify"), (None, "target")])
def test_human_target_cannot_expand_to_new_scope_or_override_a_narrower_restriction(first, second):
    from types import SimpleNamespace
    from app.requirement.semantic_review import evidence_kind, digest

    raw = METER + "；" + LANG
    spans = []
    for part in raw.split("；"):
        start = raw.index(part)
        spans.append({"start": start, "end": start + len(part), "quote": part, "kind": "target"})
    manual = {
        f"123:{part['start']}": {
            "kind": kind,
            "document_version_id": 4,
            "evidence_id": 123,
            "clause_start": part["start"],
            "evidence_digest": digest(raw),
        }
        for part, kind in zip(spans, (first, second))
        if kind
    }
    req = SimpleNamespace(
        document_version_id=4,
        meta={
            "semantic_review": {
                "source_classifications": [{"evidence_id": 123, "clauses": spans}],
                "manual_classifications": manual,
            }
        },
    )
    assert evidence_kind(req, SimpleNamespace(id=123, quote=raw)) == "clarify"


@pytest.mark.parametrize(
    "stored_edit", [None, "missing_end", "wrong_literal", "bad_kind", "missing_old_start", "bad_rows"]
)
def test_bad_classification_snapshot_cannot_convert_a_prior_restriction_to_target(stored_edit):
    from types import SimpleNamespace
    from app.requirement.semantic_review import evidence_kind, digest

    evidence = SimpleNamespace(id=13, quote=MODE)
    previous = classify_clauses(MODE)
    update = {
        "kind": "current",
        "evidence_id": 13,
        "document_version_id": 7,
        "clause_start": 0,
        "evidence_digest": digest(MODE),
    }
    if stored_edit == "wrong_literal":
        previous[0]["quote"] = LANG
    elif stored_edit == "missing_end":
        previous[0].pop("end")
    elif stored_edit == "missing_old_start":
        previous = []
    elif stored_edit == "bad_kind":
        update["kind"] = ["target"]
    elif stored_edit is None:
        update = None
    req = SimpleNamespace(
        document_version_id=7,
        meta={
            "semantic_review": {
                "source_classifications": 99
                if stored_edit == "bad_rows"
                else [{"evidence_id": 13, "clauses": previous}],
                "manual_classifications": {"13:0": update},
            }
        },
    )
    assert evidence_kind(req, evidence) == "clarify"
