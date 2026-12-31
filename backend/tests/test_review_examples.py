"""从普通入口核对设计的具体内容，不以条数替代场景质量。"""
import pytest

from app.api.preparation import Sheet
from app.requirement.preparation import preview_text


def design(text):
    result = preview_text(text, False)
    assert all(quote in text for group in result["analysis"].values() for quote in group)
    return Sheet.model_validate(result["sheet"])


@pytest.mark.parametrize("text,terms", [
    ("客户付全款，渠道商先交定金。", ("身份", "首款", "欠款")),
    ("订单可进行改签（补差价不退款）", ("高", "低", "同价", "0.01", "补差", "重试", "退款流水")),
    ("尾款不支持经销商主动退款。", ("代办", "发起方", "定金", "尾款")),
    ("定金超时未完成下单扣除阶梯违约金。", ("任务", "已完成", "到期", "档位")),
    ("批量换单，取消原订单、生成新订单。", ("中断", "新单", "重试", "旧单")),
    ("按部门汇总实收金额。", ("等额", "两笔", "分组")),
    ("订单换房后对调房型并更新库存占用。", ("对调", "归属", "总量")),
    ("报价填 0 表示不收取费用，最多支持 4 位小数。", ("0", "空值", "0.0001", "0.00001")),
    ("同一商品各分区配额之和不超过总容量。", ("两", "同时", "最后", "剩余")),
    ("在待接站名单点击核销，系统记录经办人和时间。", ("同名", "切换", "经办人", "重复")),
    ("仅待审批的单据显示审批按钮。", ("旧页", "驳回", "通过", "次数")),
    ("审批通过后自动执行退款单并释放该订单占用的库存池名额。", ("重复", "原池", "退款单")),
    ("先手动同步工单到仓库，后续每小时自动同步一次。", ("09:17", "10:00", "10:17", "接收端")),
    ("期票兑换后自动核销。", ("同一订单", "另一张", "迟到", "补发")),
    ("申请提交前需填写收款方式。", ("未填", "清空", "收款方式")),
    ("仅当已签约且资格复核通过时，才可预约。", ("已签约", "资格复核通过", "只缺")),
    ("入职登记需校验组织单元存在且状态为生效；岗位与职级组合有效；证件号码未重复。", ("失效", "职级", "证件", "重提")),
])
def test_actionable_checks(text, terms):
    sheet = design(text)
    examples = "\n".join(x.label + " " + x.expected for x in sheet.scenarios)
    assert all(term in examples for term in terms), examples
    assert "改变一项条件再试" not in examples
    assert len(set(x.label for x in sheet.scenarios)) == len(sheet.scenarios)
    assert len(sheet.scenarios) >= 2
    assert sheet.preparation and sheet.cleanup and sheet.checks
    assert any(q.question.endswith("？") and not q.answer for q in sheet.questions)


@pytest.mark.parametrize("text,absent", [
    ("本期只把文案改为“改签补差价不退款”。", "0.01"),
    ("禁止改签，补差价规则不变。", "同价"),
    ("仅展示退款记录，不调整库存占用。", "原池"),
    ("不支持批量换单。撤销动作只显示提示。", "旧单"),
    ("下期考虑每小时同步，当前只查看上次同步状态。", "09:17"),
    ("手动同步凭证到接收端。日志每小时自动清除。", "09:17"),
    ("仅展示票据核销状态，不自动核销。", "补发"),
    ("库存规则不变。系统只显示配额上限。", "同时提交"),
    ("旧版约定订单改签补差价不退款。本次仅新增订单筛选项。", "补差记录"),
    ("仅更新文字「同一订单另一张票」。", "迟到"),
    ("档案填写必填字段「金额」时显示提醒。", "出款"),
])
def test_not_inferred_from_background_or_labels(text, absent):
    assert absent not in str(design(text))


def test_known_deadline_is_not_an_open_question():
    for text in ("期票兑换后须在 2 分钟内自动核销。", "期票兑换后自动核销，时限为120秒。"):
        sheet = design(text)
        assert "最晚何时完成" not in str(sheet.questions)
        assert "起算" in str(sheet.questions)
    assert "最晚何时完成" in str(design("期票兑换后自动核销。").questions)


def test_limit_and_filter_many_independent_checks():
    mixed = "。".join([
        "首款付全款、渠道先交定金，订单可改签补差价不退款",
        "订单改签后对调房型并释放库存池名额，审批通过后自动退款",
        "定金超时未完成下单扣除阶梯违约金，按分店汇总实收金额",
        "需批量转换订单，取消旧订单、生成新订单，期票兑换后自动核销",
        "价格填0表示不收费，最多支持4位小数，折扣最多支持3位小数",
        "审批通过后自动执行退款单并释放库存池名额，另记录签收经办人",
        "先手动同步到接收端，后续每小时自动同步一次",
        "每组配额合计不超过100件，金额高于300元审批，费用按15%收取",
    ])
    result = preview_text(mixed, False)
    Sheet.model_validate(result["sheet"])
    assert "抽样" in str(result)


@pytest.mark.parametrize("raw,required,excluded", [
    ("订单生成后只支持线下改签，不退差价，本期不支持自动退款。", ["线下", "线上", "差价"], ["补差已扣", "补差确认", "模拟退款申请"]),
    ("退款失败才允许人工重试，支付失败禁止发起退款。", ["退款失败", "支付失败", "人工重试"], ["模拟退款申请"]),
    ("接口超时不再自动重试。下期支持补发排队。", ["首次", "超时", "请求次数"], ["模拟退款", "补发排队"]),
    ("失败后只允许在第一次提交的24小时内重试，最多3次。", ["耗尽", "窗口", "计次"], ["支付流水"]),
    ("如果核销失败则转入人工队列，是否还允许退款？", ["人工队列", "入队", "失败"], ["模拟退款"]),
    ("关闭自动核销，保留人工核销。期票兑换时不再自动核销。", ["人工", "触发次数"], ["补发", "原回执迟到"]),
    ("每个仓库的两个分区各自不能超过 6 件，合计不得超过 10 件。", ["6 + 5", "7 + 2", "6 + 4"], ["审批"]),
    ("每艘船的 A 池和 B 池各自不能超过 6 间，合计不得超过 10 间。", ["6 + 5", "7 + 2"], []),
    ("员工离职时未交工牌不能提交办理申请。", ["工牌", "补交", "未交"], ["付款状态", "支付"]),
    ("退款金额超过100元需要双人审核。", ["一人", "两人", "同一人"], []),
    ("入职登记只需填写紧急联系人。", ["紧急联系人", "未填"], ["证件重复", "薪资方案"]),
    ("发生异常时仅提醒管理员，不允许系统重试。", ["重试", "请求次数"], ["自动重试三次"]),
    ("换货订单仅调整改签按钮文案为「补差价不退款」。", ["文案"], ["支付流水", "补差已扣"]),
    ("如果未付清不得办理入住，是否允许延期？", ["入住"], ["延期必然"]),
])
def test_cross_domain_boundaries(raw, required, excluded):
    sheet = design(raw)
    directions = str(sheet.scenarios)
    assert all(k in directions for k in required), directions
    assert all(k not in directions for k in excluded), directions


@pytest.mark.parametrize("text,keys,absent", [
    ("查询日期范围不可超过3个月，逐个点击目标日期后再选择相应产品。", ["2、3、4个月", "月末", "未选"], ["等值不满足"]),
    ("订单内单个床位可单独退订（如同行 4 人中 1 人取消）并释放库存。", ["未退", "归属", "部分"], ["3、4、5人", "0、1、2人"]),
    ("团体最多5人（例如两组各2人）。", ["4、5、6人"], ["1、2、3人"]),
    ("导出列表点击保存后，统计计数即时减少，导出的 Excel 名单自动同步最新人员信息。", ["文件", "计数", "旧"], ["接收端"]),
    ("修改完成后，导出的人事表自动同步最新入职信息。", ["导出", "旧"], ["接收端"]),
    ("同步名单到外部仓库，同时导出名单文件。", ["接收端"], []),
    ("保存商品为草稿，对外不可见。预览后点击发布并二次确认，方可对外展示。", ["草稿", "取消", "发布"], []),
    ("排序号数值越小越靠前，默认不置顶。结束日期留空表示长期展示。", ["同值", "留空", "置顶"], []),
    ("系统自动带入当前客户的价格政策、授信与可用余额。", ["切换", "余额", "试算"], ["实际扣款成功"]),
    ("编辑员工时须处于生效且未离职状态，建议事前核实姓名。", ["只缺", "未离职"], ["事前核实姓名"]),
    ("全部清点完毕后，完成状态和签收记录同步至调度总台。", ["清点", "最后", "接收"], []),
])
def test_additional_sources(text, keys, absent):
    result = preview_text(text, False)
    items = str(Sheet.model_validate(result["sheet"]).scenarios)
    assert all(k in items for k in keys), items
    assert all(k not in items for k in absent), items
