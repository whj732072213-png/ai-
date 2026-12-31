"""分别核查文档背景、非阻塞观察与真正的产品行为。"""
import pytest

from app.api.preparation import Sheet
from app.models import BusinessRule, Execution
from app.requirement.preparation import analyze, preview_text
from app.requirement.preparation_rules import review_source
from app.requirement.semantic_review import assess_expectation
from tests.test_design_guidance import prepare, progress
from tests.test_preparation import api

AUDIENCE = ("平台服务对象横跨普通员工、各级管理者与人力资源、财务专业角色，同一功能在不同角色下的"
            "可见范围与可操作动作差异明显，因此本文档在功能描述之外，单列权限矩阵、状态机、计算公式与异常场景，"
            "减少实现与验收阶段的歧义")
OBSERVE = "诗歌、代码、公式、表格类文本的摘要效果不稳定，本期不做专项优化，测试时需单独记录表现，不作为验收阻塞项"
PAIN = "在文档助手产品中，用户上传或粘贴长文本后往往需要通读全文才能获取结论，阅读成本高"
CHANGE = "规则变更需同步更新本章并记录修订版本"
REAL = "提交后必须主管审批"


@pytest.mark.parametrize("raw", [
    AUDIENCE, PAIN, CHANGE,
    "读者对象为产品经理、前端与后端开发工程师、测试工程师、运营配置人员以及财务对账人员",
    "本文档面向产品、研发、测试与客服人员",
    "规则调整后应同步修订本文档并登记修订记录",
    "客服经常需要切换多个页面核对申请状态，处理效率低",
    "在排班系统中，经理常常需要人工汇总各部门数据，沟通成本较高",
    "本文档为减少理解歧义，单列访问权限与审批流程",
    "假期额度管理，含年假折算、结转与失效",
    "仓储管理，包括入库、盘点、批量导出",
    "组织架构与编制管理，含生效日期与历史版本",
    "组织管理，包括部门、职级、生效时间",
])
def test_reference_material_does_not_supply_actions_parameters_or_claims(raw):
    d = preview_text(raw + "。", False, with_actions=True)
    assert d["analysis"]["context"] == [raw] and not d["analysis"]["rules"]
    assert not review_source(raw).eligible and not review_source(raw).pending
    assert not assess_expectation(raw, raw, raw)["eligible"]
    assert not d["action_preview"]["rows"] and not d["action_preview"]["eligible"]
    sheet = d["sheet"]
    Sheet.model_validate(sheet)
    assert "目标待确认" in sheet["checks"]
    assert not any(label in str(sheet) for label in ("同名", "刷新", "先修改后放弃", "保存初态",
                                                     "再次操作", "越权泄露", "两个不同权限", "模拟退款"))


@pytest.mark.parametrize("raw", [
    OBSERVE,
    "复杂表格本次不做专项优化，测试阶段单独记录表现，不作为验收阻塞项",
    "语音识别在强噪声下效果不稳定，本期暂不专项优化，测试时单独记录结果，不阻塞验收",
])
def test_non_blocking_observations_are_kept_without_becoming_a_promise(raw):
    d = preview_text(raw + "。", False, with_actions=True)
    assert d["analysis"]["excluded"] == [raw]
    assert not review_source(raw).eligible and not review_source(raw).pending
    assert not assess_expectation(raw, raw, raw)["eligible"]
    Sheet.model_validate(d["sheet"])
    text = str(d["sheet"])
    assert "单独记录" in text and ("不阻塞" in text or "不作为验收阻塞" in text)
    assert "触发" not in text and "拒绝" not in text and "意外写入" not in text


@pytest.mark.parametrize("raw", [
    "文档规则变更时系统必须提醒负责人并记录版本",
    "产品必须展示文档修订记录",
    "规则变更需同步更新审批状态并记录修订版本",
    "员工经常需要查阅档案，系统必须支持一键导出",
    "仓储管理，入库后必须核对数量，盘点后禁止修改库存",
    "仓储管理，包括入库、盘点，禁止未审批出库",
    "仓储管理，包括入库、未审批不可出库",
    "权限管理，含创建角色、主管仅可查看本部门",
    "本文档面向客服，客服仅可查看本人提交的工单",
    "读者对象为普通员工，系统必须禁止批量导出工资条",
    "复杂表格本期不做专项优化，但导出后必须保留原有格式",
    "复杂表格必须能导出，本期不做专项优化，测试时需单独记录表现，不作为验收阻塞项",
    "错误不阻塞验收时必须记录操作日志",
    "当阅读成本高时，系统必须提示用户",
    "组织管理，包含部门、岗位，创建后组织编码不可修改",
])
def test_do_not_discard_product_obligations_on_vocabulary_alone(raw):
    groups, _ = analyze(raw + "。")
    assert groups["rules"] and not groups["context"] and not groups.get("excluded")
    assert review_source(raw + "。").eligible == [raw]


def test_batch_capability_with_unspecified_objects_stays_in_the_existing_review_queue():
    raw = "导出管理，含导出明细、支持批量导出"
    assert analyze(raw)[0]["rules"] == [raw]
    assert review_source(raw).pending == [raw]


def test_pure_material_and_mixed_requirement_have_distinct_portable_evidence(api):
    notes = "。\n".join([CHANGE, AUDIENCE, PAIN, OBSERVE]) + "。"
    rid, pids, cids = prepare(api, notes)
    assert not pids and not cids
    assert progress(api[0], rid)["source_coverage"]["eligible"] == 0
    text = notes + "\n" + REAL + "。"
    d = preview_text(text, False, with_actions=True)
    assert d["analysis"]["rules"] == [REAL]
    assert "单独记录" in str(d["sheet"]) and "不阻塞" in str(d["sheet"])
    rid, pids, cids = prepare(api, text)
    assert len(pids) == 1 and cids
    assert progress(api[0], rid)["source_coverage"]["eligible"] == 1
    with api[1]() as db:
        assert db.query(BusinessRule).one().description == REAL
        assert not db.query(Execution).count()
