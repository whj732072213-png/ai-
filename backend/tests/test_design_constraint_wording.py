"""自然表述交叉检查。只展开有证据的限制，不扩大提示、拒绝或保留范围。"""
import pytest

from app.requirement.preparation import preview_text
from app.requirement.preparation_rules import review_source
from tests.design_delivery_checks import assert_delivered
from tests.test_design_text_contracts import items
from tests.test_preparation import api


CAP = "报名备注最多 8 个字符，超出上限时提示并禁止提交"
FILES = "每次最多上传 3 个附件，超出时保留已选附件并提示文件数量超限"
BLOCK = "本期调整为每次最多上传 4 个附件，超出则禁止上传"
PAGES = "导出清单每页最多展示 15 条记录"
COUNT = "借阅册数必须为 2 至 5 的整数，含首尾，否则禁止提交"
STOCK = "当前只要求入库数量必须为 1 至 8 的整数，含首尾，否则拒绝入库"


@pytest.mark.parametrize(("raw","cap","action","tip"), [
    (CAP,8,"提交",True),
    ("产品说明不超过１２个字符，超出时不得保存",12,"保存",False),
    ("会议标题至多1字符，超过后拒绝提交",1,"提交",False),
])
def test_text_cap_has_real_strings_but_no_invented_copy(raw,cap,action,tip):
    rows=items(raw)
    assert [len(r.data["输入文本"]) for r in rows]==[cap-1,cap,cap+1]
    for r in rows:
        assert r.data["上限"]==cap and r.data["字符数"]==len(r.data["输入文本"])
        assert not any(word in r.outcome for word in ("保存成功","提交成功","禁用按钮","变红"))
        assert raw==r.basis
    assert "禁止"+action in rows[-1].outcome
    assert ("提示" in rows[-1].outcome)==tip
    assert not any("禁止" in r.outcome for r in rows[:-1])


@pytest.mark.parametrize("raw", [FILES, FILES.replace("附件","图片").replace("文件数量","图片数量")])
def test_keep_files_and_prompt_does_not_prove_which_file_is_rejected(raw):
    rows=items(raw)
    assert [r.data["尝试数量"] for r in rows]==[2,3,4]
    last=rows[-1]
    assert "保留" in last.outcome and "提示" in last.outcome and "超限" in last.outcome
    assert "拒绝" not in last.outcome and "禁止上传" not in last.outcome
    assert len(set(last.data["样本标记"]))==4 and last.question


def test_count_rejection_does_not_imply_previous_items_are_kept_or_a_prompt_is_required():
    rows=items(BLOCK)
    assert [r.data["尝试数量"] for r in rows]==[3,4,5]
    assert "禁止上传" in rows[-1].outcome
    assert not any(term in rows[-1].outcome for term in ("提示","保留","第 5 个"))
    old="原先每次最多上传 2 个附件。"
    state=review_source(old+BLOCK+"。")
    assert state.eligible==[BLOCK]


@pytest.mark.parametrize("raw", [PAGES,"出库列表单页不超过15条","查询结果，每页至多15条数据"])
def test_page_limit_needs_no_redundant_pagination_keyword(raw):
    rows=items(raw)
    assert [r.data["命中条数"] for r in rows]==[0,14,15,16]
    assert rows[-1].data["最少非空页数"]==2
    assert "至少" in rows[-1].outcome and "无重复" in rows[-1].outcome


@pytest.mark.parametrize(("raw","field","action"), [
    (COUNT,"借阅册数","提交"),(STOCK,"入库数量","入库"),
    ("装箱件数必须为2至6之间的整数（包含两端），否则拒绝出库","装箱件数","出库"),
])
def test_integer_subject_and_rejected_action_remain_independent(raw,field,action):
    rows=items(raw)
    assert all(r.data["核对项"]==field for r in rows)
    assert "禁止"+action in rows[0].outcome and "禁止"+action in rows[-1].outcome
    assert any("不是整数" in r.outcome for r in rows)


@pytest.mark.parametrize("raw", [
    CAP.replace("8","8 0"),CAP.replace("8","8.5"),CAP.replace("8","100000"),CAP.replace("8","0"),
    CAP.replace("最多","至少"),CAP.replace("字符","字节"),CAP.replace("禁止","允许"),
    CAP+"，但加急单例外","建议"+CAP,"假如"+CAP,"未限制"+CAP,"下期"+CAP,"本期不做："+CAP,
    FILES.replace("3","0"), FILES.replace("3","3 0"), FILES.replace("已选附件","已选图片"),
    FILES.replace("超出时","达到时"),FILES.replace("保留","不保留"),FILES+"，管理员除外",
    BLOCK.replace("本期","下一期"), BLOCK.replace("禁止","允许"),BLOCK.replace("超出","未超出"),
    PAGES.replace("最多","默认"),PAGES.replace("15","1 5"),"下期"+PAGES,"历史"+PAGES,
    "原来"+COUNT,COUNT.replace("含首尾","不含首尾"),STOCK.replace("当前只要求","上版只要求"),
])
def test_no_guessing_uncertain_input_or_scope(raw):
    view=preview_text(raw,False,with_actions=True)["action_preview"]
    assert not view["planned"], raw


@pytest.mark.parametrize(("before","after"), [
    (CAP,CAP.replace("8","7")), (PAGES,"导出清单支持分页，单页最多 12 条"),
    (FILES,BLOCK), (COUNT,COUNT.replace("5","6")),
])
def test_conflicts_across_spellings(before,after):
    result=review_source(before+"。\n"+after+"。")
    assert result.conflicts and not result.eligible


def test_concrete_wording_reaches_real_approval_and_worksheet(api):
    assert_delivered(api,[COUNT,CAP,FILES,PAGES])


def test_current_rule_does_not_adopt_next_versions_decimal_or_weaken_history():
    raw=STOCK+"。下一版支持小数录入。"
    assert review_source(raw).eligible==[STOCK]
    view=preview_text(raw,False,with_actions=True)
    assert view["analysis"]["rules"]==[STOCK]
    assert all(r["basis"]==STOCK for r in view["action_preview"]["rows"])
    for prefix in ("当前仍要求","原来要求","当前仅希望","现状：当前只要求","假设当前只要求","当前只要求原有"):
        assert not review_source(STOCK.replace("当前只要求",prefix)).eligible


def test_excluding_named_features_does_not_hide_active_instructions():
    blocked="本期不做发票导出与发票邮件通知"
    result=preview_text(blocked+"。"+PAGES+"。",False,with_actions=True)
    assert result["analysis"]["rules"]==[PAGES] and result["analysis"]["excluded"]==[blocked]
    assert result["action_preview"]["pending"]==0
    assert all(row["basis"]==PAGES for row in result["action_preview"]["rows"])


@pytest.mark.parametrize("version", ["下一版", "下个版本", "下一个版本", "后续版本"])
def test_delayed_short_release_names_apply_to_the_whole_list(version):
    raw=f"{version}才支持的功能如下：\n1. {COUNT}。\n\n本期要求：\n{PAGES}。"
    assert review_source(raw).eligible==[PAGES]
    actions=preview_text(raw,False,with_actions=True)["action_preview"]
    assert {r["basis"] for r in actions["rows"]}=={PAGES}
