"""目标、功能名、文档修订及项目痛点不是同一个层级。"""
import pytest

from app.requirement.preparation import analyze
from app.requirement.preparation_rules import review_source
from app.requirement.semantic_review import assess_expectation
from tests.test_design_guidance import prepare
from tests.test_preparation import api


@pytest.mark.parametrize("line", [
    "本文档描述客服中心的工单检索功能需求，包括字段定义、业务规则与验收标准，作为研发、测试和验收的依据",
    "本章列出需求层面必须明确处理方式的异常与边界场景，作为功能实现与测试设计的依据",
    "文档覆盖开单、退单、结算三个功能域，逐项给出业务规则与验收标准",
    "本章汇总全文的关键业务规则，编号供开发和测试在评审与用例中引用",
    "规则变更需同步更新本章并记录修订",
    "本章列出的场景是实现与测试必须覆盖的情形，处理结果与第十章业务规则存在引用关系",
    "两者不一致时以本章为准，并回写修订对应规则",
    "全文关键规则集中列于第9章，异常与边界场景集中列于第10章",
    "本期目标是通过统一的订单链路与校验机制，在提升处理速度的同时，消除因状态不同步导致的资损与客诉",
    "对应衡量指标如下",
    "结算模块使运营在数秒内获得核心信息，缩短查询路径，并为后续操作提供入口",
    "本期包含建单、查单、自动重试等能力",
    "两套系统之间靠每天人工导表对接，导致数据不一致的问题反复出现",
    "分散建设带来四类问题：同一渠道被重复对接三次，参数变更需三处同步修改",
    "旧系统的汇报关系未同步，导致审批流找不到上级，去年共发生 213 次审批流阻塞",
    "第三类是计算口径分散",
    "平台现有支付能力分散在商品交易、本地生活两个系统中，各系统分别对接交易渠道",
    "员工档案与全生命周期异动（入职、调薪、离职）",
    "资金管理：发起交易、金额与优惠明细展示、订单自动关闭",
    "考勤管理：排班、打卡、请假、补卡、月度汇总",
    "发起：申请单创建、通知发送、风险校验",
    "主流程从客户提交申请开始，到平台状态终态确认结束",
])
def test_document_and_context_never_turn_into_product_duties(line):
    groups, conflicts = analyze(line+"。")
    assert groups["context"] == [line] and not groups["unclear"] and not conflicts
    assert not review_source(line+"。").eligible
    assert not assess_expectation(line,line,line)["eligible"]


@pytest.mark.parametrize("line", [
    "本期不包含用户退款、批量删除与自动重试", "本次不包括购物车与通知",
    "上述能力在后续版本评估", "该功能在下个版本评估",
])
def test_explicit_exclusions_without_section_colons(line):
    groups,_ = analyze(line)
    assert groups.get("excluded") == [line] and not groups["rules"]
    assert not review_source(line).pending and not review_source(line).eligible
    assert not assess_expectation(line,line,line)["eligible"]


@pytest.mark.parametrize("line", [
    "功能验收以第 4 至 9 章的功能描述与第 10 章业务规则为逐条比对基准，下列各项须全部通过方可进入上线流程",
    "表 19 所列 22 个异常与边界场景全部处理正确",
    "调薪、撤回和重试的处理必须符合表 8 要求",
    "支付系统必须满足第 15 章定义的全部性能指标",
    "所有角色可见范围与表 4 权限矩阵完全一致，无越权可见",
    "绩效考核流程中的处理结果必须符合 R-11 至 R-14",
])
def test_missing_references_without_a_local_result_are_not_testable(line):
    assert not review_source(line).eligible and review_source(line).pending
    assert not assess_expectation(line,line,line)["eligible"]


@pytest.mark.parametrize("line", [
    "审批规则变更需同步更新新建单据并记录操作日志",
    "本章规定支付超过 30 分钟后必须关闭订单",
    "本期目标是订单创建后必须发送通知",
    "新流程从提交开始，提交后必须锁定库存",
    "本期不包含退款申请时，订单必须禁止发货",
    "产品必须展示文档修订记录",
    "功能验收要求本次发布前必须通过全部订单审批",  # a concrete approval condition
    "资金管理：退款超过 300 元必须主管审批",
    "审批管理：提交时必须显示确认通知、提交后必须锁定库存",
    "提交时若文档版本不一致必须阻断并回写修订记录",
    "按表 2 处理，金额为零时必须禁止提交",
    "下单后需校验金额，金额不一致时不得进入支付流程",
    "本期不做资金划拨，结算报表必须保留五年",
])
def test_keep_product_behavior_in_same_vocabulary(line):
    assert review_source(line).eligible == [line]


def test_revision_and_product_lifecycle_stay_separate_through_generation(api):
    raw = ("本章汇总全文的关键业务规则，编号供需求、开发、测试各方在评审与用例中引用。"
           "规则变更需同步更新本章并记录修订。\n"
           "本期不包含自动审批、代办提醒。\n"
           "提交后必须主管审批。")
    _, points, cases = prepare(api, raw)
    assert len(points) == 1 and cases
    assert review_source(raw).eligible == ["提交后必须主管审批"]


@pytest.mark.parametrize("raw", [
    "本次包含参数校验、超时控制与自动重试三项能力",
    "收银台：优惠展示、总价展示、倒计时",
    "风控限额与运营后台配置",
    "流程定义与第 3 章业务规则存在引用关系，两者不一致时以本章为准并回写修订规则",
])
def test_inventory_nouns_containing_time_or_back_office_are_context(raw):
    assert analyze(raw)[0]["context"] == [raw]


@pytest.mark.parametrize("raw", [
    "收银台：提交后自动重试、支付成功后自动发货",
    "本期包含提交时必须校验库存的功能",
    "收银台：前台必须展示当前价格、库存",
    "审批结束后，新发起的流程仍需确认当前节点的处理人是否具备权限",
])
def test_keep_timing_and_modal_conditions_out_of_inventory(raw):
    assert not analyze(raw)[0]["context"]


@pytest.mark.parametrize("slot", ["审批节点", "节点", "审批环节", "终端"])
def test_current_object_is_not_a_description_of_current_limitations(slot):
    text=f"转交时，必须记录当前{slot}的审批人和代理人"
    assert review_source(text).eligible == [text]
    assert not review_source(f"当前{slot}仍允许未授权人员审批").eligible
    assert not review_source(f"当前{slot}存在权限风险").eligible
