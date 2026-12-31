"""自然段中不同对象的完整约定拆开起草，保留费用、顺序、排除范围与原始证据。"""
import pytest
from app.requirement.independent_clauses import independent_parts
from app.requirement.preparation import preview_text
from app.requirement.preparation_rules import review_source
from app.requirement.semantic_review import quote_preserves_scope
from app.casegen.preparation_cases import structured_plan
from tests.design_delivery_checks import assert_delivered
from tests.test_preparation import api

PAY = "库存预留失败时不得扣款，必须提示库存不足"
AUTO = "订单超时后不得自动关闭，必须由客服手动确认"
FORM = "发票审核通过后立即锁定抬头，退回后允许修改"
ROLE = "档案导出仅限本部门主管，普通员工无权导出"
N = "员工工号在同一企业内不得重复，创建后不允许修改"
UPLOAD = "单次最多上传 4 张附件，第 5 张应被拒绝，保留已选的前 4 张"
LIMIT = "申请金额不超过 200 元时自动通过，超过 200 元时必须由主管审批"
CANCEL = "同一订单有两名游客，只取消其中一人的预订时，必须保留另一人的床位，只退被取消游客的票款"


def view(raw):
    return preview_text(raw, False, with_actions=True)["action_preview"]


@pytest.mark.parametrize("join", ["，", ", ", "，同时", "，另外，", "，此外，", "；"])
@pytest.mark.parametrize("parts", [(PAY, AUTO), (N, FORM), (LIMIT, PAY), (ROLE, UPLOAD), (CANCEL, PAY), (PAY, AUTO, ROLE)])
def test_parallel_duties_same_results_as_separate_sentences(parts, join):
    text = join.join(parts)
    spans = independent_parts(text)
    assert [text[p.start:p.end] for p in spans] == list(parts)
    assert review_source(text+"。").eligible == list(parts)
    assert view(text+"。") == view("。".join(parts)+"。")


@pytest.mark.parametrize("raw", [
    "若已绑定邮箱，"+PAY+"，"+AUTO, "当用户是会员时，"+ROLE+"，"+UPLOAD,
    "如果开航时间已确定，"+PAY+"，"+AUTO, "示例："+PAY+"，"+AUTO,
    "本期不做："+PAY+"，"+AUTO, "下期计划："+PAY+"，"+AUTO,
    "提示“"+PAY+"，"+AUTO+"”", "要求（"+N+"，"+FORM+"）", PAY+"，再"+AUTO,
    PAY+"，然后"+AUTO, PAY+"，但"+AUTO, PAY+"，"+AUTO+"，团体订单除外",
    PAY+"，"+AUTO+"，是否生效待确认", PAY+"，当月费用以财务为准，"+FORM,
    PAY+"，"+AUTO+"？", PAY+"，，"+AUTO, PAY+"，同时，", PAY+"，"+AUTO+"（仅会员）",
    CANCEL+"，需扣除每人50元手续费", "提交成功后必须生成申请编号，并记录申请人的工号",
    "如库存锁定失败，禁止扣款并提示“库存不足，"+AUTO+"”",
])
def test_no_split_from_prefix_qualifier_shared_subject_or_quote(raw):
    assert not independent_parts(raw)
    assert not any(r["basis"] in (PAY, AUTO, UPLOAD, FORM, CANCEL) for r in view(raw)["rows"])


@pytest.mark.parametrize("suffix", ["。以上规则只对会员开放。", "。上述规则仅对新订单生效。", "。但仅限会员。"])
def test_later_qualifier_applies_to_whole_sentence(suffix):
    raw = PAY+"，"+AUTO+suffix
    assert not view(raw)["rows"]
    assert not quote_preserves_scope(raw,PAY)
    assert not quote_preserves_scope(raw,AUTO)


def test_ambiguous_or_conflicting_terms_cannot_generate_two_answers():
    text = ROLE+"，"+ROLE.replace("主管","经理")+"，"+FORM
    assert review_source(text).eligible == [FORM]
    assert not structured_plan(text, text).items
    assert all(r["basis"] == FORM for r in view(text)["rows"])


@pytest.mark.parametrize("join", ["，", "，另外，", "，同时"])
def test_goes_to_approved_coverage_and_worksheet(api, join):
    assert_delivered(api, [PAY, AUTO, FORM], separator=join)


def test_only_exact_sources_allow_connectors():
    assert not quote_preserves_scope("未确认，另外，"+PAY+"，"+AUTO, AUTO)
    assert not quote_preserves_scope("除非另行批准，同时"+AUTO, AUTO)


def test_existing_preparation_retains_the_complete_citation_when_now_splittable(api, monkeypatch):
    from app.models import BusinessRule, TestCase, TestPoint, Requirement
    from app.requirement import preparation
    from tests.test_preparation_generation import create, generate, cases
    from tests.test_design_depth import approve_all
    from tests.test_design_guidance import progress

    c, sessions = api
    raw = PAY + "，同时" + AUTO
    with monkeypatch.context() as old:
        old.setattr(preparation, "independent_parts", lambda _: ())
        rid = create(c, raw + "。")
    with sessions() as db:
        previous = db.get(Requirement, rid).meta
        assert db.query(BusinessRule).one().description == raw
    assert review_source(raw).eligible == [PAY, AUTO]
    assert generate(c, rid)["inserted"] == 1
    with sessions() as db:
        points = [db.query(TestPoint).one().id]
    assert cases(c, points)["inserted"] == 4
    with sessions() as db:
        assert {x.expected_result for x in db.query(TestCase)} == {raw}
        ids = [x.id for x in db.query(TestCase)]
    approve_all(c, points, ids)
    state = progress(c, rid, collect=True)["source_coverage"]
    assert state["eligible"] == state["covered"] == 1
    assert state["checks"]["covered"] == 4
    with sessions() as db:
        assert db.get(Requirement, rid).meta == previous
