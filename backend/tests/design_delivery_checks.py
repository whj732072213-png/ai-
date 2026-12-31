"""比较同一原文从未保存预览到已审核人工核验单的每个字段。仅在临时库中使用。"""
from app.models import Execution, TestCase
from app.requirement.preparation_rules import review_source
from tests.test_design_depth import approve_all
from tests.test_design_guidance import prepare, progress
from tests.test_design_text_contracts import items
from tests.test_preparation import preview


def assert_delivered(api, clauses, separator="。\n"):
    text = separator.join(clauses) + "。"
    c, sessions = api
    expected = [item for clause in clauses for item in items(clause)]
    assert review_source(text).eligible == list(clauses)
    draft = preview(c, text, project_id=11)["action_preview"]
    assert not draft["truncated"] and not draft["pending"] and not draft["unmapped"]
    assert draft["eligible"] == len(clauses)
    assert len(draft["rows"]) == len(expected)
    rid, points, ids = prepare(api, text)
    assert len(points) == len(clauses) and len(ids) == len(expected)
    with sessions() as db:
        assert not db.query(Execution).count()
        rows = db.query(TestCase).filter_by(requirement_id=rid).order_by(TestCase.id).all()
        for suggested, item, case in zip(draft["rows"], expected, rows, strict=True):
            assert case.status == "needs_review" and case.expected_result == case.evidence[0]["quote"] in text
            conditional = any("条件分支" in msg for msg in case.quality_issues)
            if item.exploratory:
                assert not item.outcome and item.question in case.quality_issues
                assert any("待确认" in msg for msg in case.quality_issues)
            else:
                assert not conditional
            assert suggested["line"] == 1 + text[:text.index(item.basis)].count("\n")
            assert suggested["basis"] == item.basis == case.expected_result
            assert suggested["setup"] == item.setup and case.preconditions == [item.setup]
            assert suggested["data"] == item.data == case.test_data
            assert suggested["steps"] == item.steps and case.steps == item.instructions()
            assert suggested["outcome"] == item.outcome and suggested["question"] == item.question
    approve_all(c, points, ids)
    result = progress(c, rid, collect=True)
    checks = result["source_coverage"]["checks"]
    assert not checks["unmatched_cases"] and not checks["unmapped"]
    assert checks["covered"] == checks["planned"] == draft["planned"] == sum(bool(e.outcome) for e in expected)
    assert checks["exploratory_reviewed"] == draft["exploratory"] == sum(e.exploratory for e in expected)
    assert len(result["bundle"]["items"]) == len(ids) == len(checks["rows"])
    for suggested, item in zip(draft["rows"], checks["rows"], strict=True):
        assert item["case_id"] in ids
        for key in ("line", "title", "basis", "outcome", "question", "exploratory"):
            assert item[key] == suggested[key]
