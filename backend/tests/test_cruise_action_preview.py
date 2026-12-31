"""预览、准备单和生成共用已核实的跨句方案，同一份原文不能逐条重新识别。"""
import pytest

from app.requirement import preparation, preparation_rules, related_checks
from tests.test_cruise_preparation import APPROVAL, CHANGE, RELEASE, PAY, DUE, SWAP, SYNC
from tests.test_preparation import API, api, body, preview, save


MOVE = "订单号 A-01 换房后系统自动更新库存占用。"
RETURN = "订单号 A-01 退票后系统自动释放库存池名额。"


def _assert_move(draft, count):
    title = "换房后部分退票与整单全退分别查库存"
    panel = draft["action_preview"]
    rows = [r for r in panel["rows"] if r["title"] == title]
    assert len(rows) == count
    assert sum(r["label"] == title for r in draft["sheet"]["scenarios"]) == count
    questions = [q for q in draft["sheet"]["questions"] if "同房仍有人" in q["question"]]
    assert len(questions) == count
    if rows:
        assert rows[0]["exploratory"] and not rows[0]["outcome"]
        assert rows[0]["basis"] == RETURN.rstrip("。")
        assert questions == [{"question": rows[0]["question"], "answer": ""}]


def test_late_pair_does_not_disappear_when_core_scenarios_are_sampled(api):
    c, _ = api
    filler = [f"第{k}类订单必须保存对应商品编号。" for k in "甲乙丙丁戊己庚辛壬癸"]
    raw = "\n".join([*filler[:8], MOVE, RETURN, *filler[8:]])
    draft = preview(c, raw, project_id=11)
    assert draft["action_preview"]["eligible"] == 12
    assert "抽样" in draft["notice"]
    _assert_move(draft, 1)
    for text in (raw.replace(RETURN, ""), raw.replace(RETURN, RETURN.replace("A-01", "B-01")),
                 raw.replace(RETURN, RETURN * 2), raw.replace(RETURN, "是否" + RETURN[:-1] + "？")):
        _assert_move(preview(c, text, project_id=11), 0)


def test_repeat_preview_separates_project_evidence_and_rechecks_source_at_save(api):
    from app.models import Document, Requirement, ReviewRecord

    c, sessions = api
    peer = save(c, preview(c, MOVE, project_id=11))
    source = save(c, preview(c, SYNC, project_id=12))
    raw = MOVE + RETURN
    with sessions() as db:
        audit = db.query(ReviewRecord.__table__).order_by(ReviewRecord.id).all()
    for pid, expected in ((11, [peer["id"]]), (12, []), (11, [peer["id"]])):
        draft = preview(c, raw, project_id=pid)
        assert draft["project_id"] == pid
        _assert_move(draft, 1)
        assert [h["id"] for h in preview(c, RETURN, project_id=pid)["related_checks"]] == expected
    args = dict(mode="revision", source_id=source["id"], project_id=12)
    wrong = c.post(API+"/preview", json={**args, "project_id": 11, "text": raw})
    assert wrong.status_code == 404
    first = preview(c, raw, **args)
    changed = preview(c, MOVE, **args)
    _assert_move(first, 1)
    _assert_move(changed, 0)
    assert changed["source"]["id"] == first["source"]["id"] == source["id"]
    assert first["source_token"] == changed["source_token"]
    with sessions() as db:
        db.get(Requirement, peer["id"]).stale = True
        db.get(Document, db.get(Requirement, source["id"]).document_id).version += 1
        db.commit()
    assert preview(c, RETURN, project_id=11)["related_checks"] == []
    assert c.post(API + "/preview", json={**args, "text": raw}).status_code == 409
    assert c.post(API, json=body(first)).status_code == 409
    with sessions() as db:
        assert db.query(Requirement).count() == 2
        assert db.query(ReviewRecord.__table__).order_by(ReviewRecord.id).all() == audit


@pytest.mark.parametrize("parts,links", [
    ((CHANGE, APPROVAL, RELEASE), 1),
    ((CHANGE, APPROVAL, RELEASE, SWAP, SYNC, PAY, DUE), 3),
    ((CHANGE, APPROVAL, SYNC, PAY), 0),
])
def test_preview_shares_one_verified_plan_even_when_empty(monkeypatch, parts, links):
    raw = "\n".join(parts)
    calls = []
    reads = []
    original = related_checks.combinations
    supported = preparation_rules.supported_quotes
    expected = list(original(supported(raw)))
    assert len(expected) == links

    def combinations(quotes):
        if len(quotes) > 1:
            calls.append(tuple(quotes))
        yield from original(quotes)

    def read(text):
        if text == raw:
            reads.append(text)
        return supported(text)

    monkeypatch.setattr(related_checks, "combinations", combinations)
    monkeypatch.setattr(preparation_rules, "supported_quotes", read)
    d = preparation.preview_text(raw, False, with_actions=True)
    panel = d["action_preview"]
    assert panel["exploratory"] == sum(r["exploratory"] for r in panel["rows"])
    assert panel["planned"] == sum(not r["exploratory"] for r in panel["rows"])
    for check, quote in expected:
        [row] = [r for r in panel["rows"] if r["title"] == check.title]
        assert row["exploratory"] and row["basis"] == quote and row["question"] == check.question
        assert not row["outcome"] and row["steps"] == list(check.steps)
        assert [q["question"] for q in d["sheet"]["questions"]].count(check.question) == 1
    assert (len(calls), len(reads)) == (1, 0)


@pytest.mark.parametrize("legacy", [True, False])
def test_current_and_legacy_groups_keep_their_basis_beside_a_joint_question(api, monkeypatch, legacy):
    from app.models import BusinessRule, Requirement, TestCase, TestPoint
    from tests.test_design_depth import approve_all
    from tests.test_design_guidance import progress
    from tests.test_design_independent_clauses import MODE, PRE
    from tests.test_preparation_generation import cases, create, generate

    c, sessions = api
    grouped = MODE + "；" + PRE
    raw = "\n".join((grouped + "。", CHANGE, APPROVAL, RELEASE))
    preview = preparation.preview_text(raw, False, with_actions=True)
    [(check, anchor)] = related_checks.for_source(raw)
    assert sum(r["title"] == check.title for r in preview["action_preview"]["rows"]) == 1
    assert sum(q["question"] == check.question for q in preview["sheet"]["questions"]) == 1
    with monkeypatch.context() as historical:
        if legacy:
            historical.setattr(preparation, "independent_parts", lambda _: ())
        rid = create(c, raw)
    with sessions() as db:
        original = db.get(Requirement, rid).meta
        stored = {r.description for r in db.query(BusinessRule)}
        assert stored == set(([grouped] if legacy else [MODE, PRE]) + [q.rstrip("。") for q in (CHANGE, APPROVAL, RELEASE)])
    assert generate(c, rid)["inserted"] == len(stored)
    with sessions() as db:
        points = [p.id for p in db.query(TestPoint)]
    assert cases(c, points)["failed"] == 0
    with sessions() as db:
        items = db.query(TestCase).all()
        assert {i.expected_result for i in items} == stored
        [cid] = [i.id for i in items if i.name == check.title]
        ids = [i.id for i in items]
    approve_all(c, points, ids)
    result = progress(c, rid, collect=True)
    scope = result["source_coverage"]
    assert scope["eligible"] == len(stored)
    [row] = [r for r in scope["checks"]["rows"] if r["case_id"] == cid]
    assert row["exploratory"] and row["basis"] == anchor and row["question"] == check.question
    assert not any(r["case_id"] == cid for r in scope["checks"]["unmatched"])
    [entry] = [i for i in result["bundle"]["items"] if i["label"] == check.title]
    assert check.question in entry["expected"] and anchor in entry["expected"]
    with sessions() as db:
        assert db.get(Requirement, rid).meta == original
