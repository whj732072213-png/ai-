"""把整句字段约束拆成单因素可失败的样本。"""
import pytest

from app.casegen.preparation_cases import structured_plan
from app.requirement.preparation_rules import review_source
from tests.test_preparation import api, preview


@pytest.mark.parametrize("quote,field,lo,hi",[
    ("2. 标题必填，长度 1–200 字符；正文必填", "标题", 1, 200),
    ("4、 课程名称必填且 2 到 40 个字符", "课程名称", 2, 40),
    ("1) 门店名称必填，长度为3~37字符", "门店名称", 3, 37),
    ("姓名必填，长度 1–100 字符", "姓名", 1, 100),
    ("简介最多 120 字", "简介", None, 120),
])
def test_actual_endpoints_and_isolated_input_results(api,quote,field,lo,hi):
    c,_=api
    raw=quote+"。"
    d=preview(c,raw)
    p=d["action_preview"]
    assert not p["unmapped"] and not p["pending"]
    rows=[r for r in p["rows"] if r["data"].get("字段")==field]
    assert rows and all(r["basis"]==quote and r["outcome"] and len(r["steps"])>=2 for r in rows)
    lengths={r["data"]["长度"]:r["data"]["符合长度"] for r in rows}
    assert lengths[hi] and not lengths[hi+1]
    if lo:
        assert lengths[lo] and not lengths[lo-1] and not lengths[0]
    else:
        assert 0 not in lengths
    if "正文" in quote:
        assert any(r["data"].get("字段")=="正文" and "空" in r["outcome"] for r in p["rows"])


def test_email_uses_only_generated_addresses_and_comparison_subjects(api):
    c,_=api
    raw="6. 邮箱必填且必须符合邮箱格式，同一邮箱只能建档一次。"
    p=preview(c,raw)["action_preview"]
    assert not p["unmapped"] and not p["pending"]
    assert {"留空","格式无效","重复使用","不同地址","并发使用"} <= {r["data"]["样本"] for r in p["rows"]}
    race=next(r for r in p["rows"] if r["data"]["样本"]=="并发使用")
    assert "至多" in race["outcome"] and "两" in str(race["steps"])
    assert "@" not in str(p)


@pytest.mark.parametrize("kind,upper",[("栏目",3),("分类",4),("目录",5)])
def test_tree_controls_keep_key_scope_and_cycle_direction(api,kind,upper):
    c,_=api
    raw=f"""1. {kind}包含：名称、父{kind}（可空，最多支持{upper}级层级）。
2. {kind}名称必填、长度 2–35 字符，同一父{kind}下名称不得重复。
3. 不能把某个{kind}自身或它的后代{kind}设置为自己的父{kind}（防止循环引用）。"""
    panel=preview(c,raw)["action_preview"]
    assert panel["eligible"]==3 and not panel["unmapped"]
    data=[r["data"] for r in panel["rows"]]
    assert {1,upper,upper+1} <= {d.get("层级") for d in data}
    assert {"自己","后代"} <= {d.get("新父节点") for d in data}
    assert any(d.get("同父") is True for d in data)
    assert any(r["data"].get("同父") is False and r["question"] for r in panel["rows"])


def test_different_wordings_in_recap_keep_both_sources_without_counting_one_check_twice(api):
    c,_=api
    raw="1. 标题必填，长度 1–88 字符；正文必填。\n\n## 数据校验规则（汇总）\n3. 标题必填且 1–88 字符；正文必填。"
    d=preview(c,raw)
    assert len(d["analysis"]["rules"])==2
    rows=d["action_preview"]["rows"]
    assert {1,4}=={r["line"] for r in rows}
    assert len({r["title"] for r in rows})==len(rows)
    assert any("汇总" in r["title"] and "一致" in r["outcome"] for r in rows if r["line"]==4)
    assert not any(r["line"]==4 and r["data"].get("长度") for r in rows)
    conflict=review_source(raw.replace("且 1–88","且 1–87"))
    assert conflict.conflicts and not conflict.eligible


@pytest.mark.parametrize("raw",[
    "标题必填，长度2–1字符", "简介最多0字", "标题必填且1–99字符，具体以配置为准",
    "昵称必填且1–4个字符，外部用户除外", "标题可选，长度1-50字符", "邮箱必填且全局唯一吗？",
    "若为内部员工，标题必填且1–8字符", "分类名称必填、长度1–50字符，同一父部门下名称不得重复",
    "目录包含：名称、父目录（可空，最多支持100000级层级）",
])
def test_unsupported_clauses_do_not_make_hard_conclusions(raw):
    from app.requirement.field_contracts import field_contract
    assert not field_contract(raw)
    assert all("符合长度" not in r.data for r in structured_plan(raw,raw).items)
