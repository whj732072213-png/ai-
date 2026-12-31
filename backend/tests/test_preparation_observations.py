"""同一套粘贴入口验证相邻对象、限定条件和误触发，不以出现业务名词算命中。"""
import pytest

from app.api.preparation import Sheet
from app.requirement.preparation import preview_text
from tests.test_preparation import api, preview, read, save


def draft(text):
    data = preview_text(text, False)
    assert all(line in text for lines in data["analysis"].values() for line in lines)
    assert data["analysis"]["rules"], text
    sheet = data["sheet"]
    Sheet.model_validate(sheet)
    assert not any(q["answer"] for q in sheet["questions"])
    return sheet


def directions(sheet):
    return "\n".join(f'{x["label"]} {x["expected"]}' for x in sheet["scenarios"])


@pytest.mark.parametrize(
    "text",
    [
        '只把按钮文案由“提交”改成“申请退款”，不改原有业务逻辑。',
        '详情必须显示“同步失败，请联系管理员”，本期不做自动同步。',
        '本期只增加“退款”筛选项。暂不调整退款流程。',
        '订单仅新增“按退款时间查询”筛选项，筛选不触发退款。',
        '开航后页面必须显示“请勿退款或改签！”',
        '本次只改按钮名为「支付金额不超过100元」，不改支付校验。',
        '新增退款状态筛选条件，不改变退款流程。',
        '导出时新增退款时间列，沿用原权限。',
        '改签成功后仅显示退款进度，不自动退款。',
        '暂不支持游客同步，在船票详情页显示上一次同步结果。',
        '详情页展示最后一次同步时间。',
    ],
)
def test_display_does_not_order_a_transaction(text):
    sheet = draft(text)
    actions = directions(sheet)
    assert not any(k in str(sheet) for k in (
        "模拟退款申请", "发起退款申请", "外部模拟接收端", "自动同步的交界处", "独立测试账本",
        "边界对照 ·", "重复放款", "延迟和重复回执", "走取消与确认分支",
    )), actions
    assert any(k in actions for k in ("文案", "展示", "筛选", "字段", "导出", "显示", "界面"))


@pytest.mark.parametrize("text", [
    "关闭自动核销，保留人工核销。期票兑换时不再自动核销。",
    "未核销的票可退，已核销的票不允许退款。",
    "新增船票列表筛选项。核销记录仅支持查看。",
    "本期不做退款。保留原有同步。禁止新增核销入口。",
])
def test_no_new_exchange_or_remote_sync_from_distinct_conditions(text):
    sheet = draft(text)
    assert not any(k in str(sheet) for k in ("兑换后不手动核销", "核销回执前后", "外部模拟接收端", "模拟回执延迟"))
    if "不做退款" in text:
        assert "模拟退款申请" not in str(sheet)


@pytest.mark.parametrize(
    "text,yes,no",
    [
        ("尾款不支持经销商主动退款。", ("发起方", "尾款", "流水"), ("模拟退款申请，核对实付",)),
        ("订单改签只收补差价，不退差价。", ("差价", "流水"), ("模拟退款申请",)),
        ("退票审批通过后，系统自动流转执行对应退款单并同步释放该订单所占用的库存池名额。",
         ("释放", "重复", "库存", "退款单"), ("接收端", "测试时钟", "外部模拟")),
        ("改房型或升舱后系统自动更新库存占用并记录。", ("原", "占用", "记录", "其他"), ("自动同步",)),
        ("按场次自动汇总预付款总额。", ("明细", "合计", "分组"), ("违约金",)),
        ("同一房型各库存池配额合计不能超过物理容量。", ("合计", "刚好", "超", "重开"), ("金额",)),
        ("每个仓库的多个库区合计不得超过总容量。", ("合计", "刚好", "重开"), ("票",)),
        ("全陪票价格填 0 表示不收费，最多支持 4 位小数。", ("0", "空值", "4 位", "5 位", "回读"), ("四舍五入后通过",)),
        ("折扣系数最多支持2位小数。", ("2 位", "3 位", "回读"), ("4 位小数", "免收")),
        ("仅状态为「待审批」的申请单才显示「审批」按钮，已通过单据只可查看。",
         ("同一", "入口", "刷新", "状态"), ("允许再次通过",)),
        ("仅允许待审核的申请单进行审核，已驳回单据不得再次通过。",
         ("入口", "状态", "返回"), ("允许再次通过",)),
        ("在待接站的游客行点击「核销」，系统记录核销时间和经办人。",
         ("经办人", "时间", "相邻"), ("兑换后", "退款流水")),
        ("导出乘客信息时必须隐藏手机号中间4位。禁止导出证件号。",
         ("脱敏", "文件", "原值"), ("使用真实",)),
        ("订单取消后按实付金额的10%收取手续费。", ("基数", "精度"), ("9、10、11%",)),
        ("开航当天手动同步到外部系统，之后每小时自动同步一次。", ("接收端", "手动", "自动", "触发来源"), ("库存",)),
        ("支付回调要同步到合作平台，展示最近一次同步时间。", ("接收端", "对象"), ("库存",)),
        ("订单只改文案为“退款”。商品数量改变后同步库存至外部仓库。",
         ("接收端", "文案"), ("模拟退款申请",)),
        ("期票兑换后自动核销。详情仅新增“退款”按钮文案。", ("触发来源", "同一张票"), ("独立测试账本",)),
    ],
)
def test_targeted_observation(text, yes, no):
    sheet = draft(text)
    methods = "\n".join(x["expected"] for x in sheet["scenarios"]) + sheet["preparation"] + "\n".join(
        q["question"] for q in sheet["questions"]
    )
    for word in yes:
        assert word in methods
    assert not any(word in str(sheet) for word in no)
    assert sheet["checks"] and sheet["cleanup"]


@pytest.mark.parametrize("left,right", [
    ("小于100元", "大于等于100元"),
    ("未满18周岁", "满18周岁"),
    ("低于35公斤", "不低于35公斤"),
])
def test_same_value_different_comparison(left, right):
    sheet = draft(f"甲组{left}时免审。乙组{right}时须复核。")
    observations = [x for x in sheet["scenarios"] if x["label"].startswith("边界对照")]
    assert len(observations) == 2 and observations[0]["label"] != observations[1]["label"]
    assert "等值不满足「" + left + "」" in observations[0]["expected"]
    assert "等值满足「" + right + "」" in observations[1]["expected"]


@pytest.mark.parametrize("text,needle,absent", [
    ("存在定金未付仍能申请退票的风险，优化后未支付定金禁止提交退票申请。", "禁止提交退票申请", "仍能申请"),
    ("游轮出发当天前2小时禁止改签，之后是否可申请退票？", "禁止改签", "是否可申请"),
    ("如果核销失败则转入人工队列，是否还允许退款？", "如果核销失败则转入人工队列", "允许退款"),
    ("改签差价不得低于0元，跨币种待定。", "不得低于0元", "跨币种"),
])
def test_transition_keeps_the_condition_and_does_not_choose_unknown(text, needle, absent):
    data = preview_text(text, False)
    target = str(data["analysis"]["rules"])
    assert needle in target and absent not in target
    assert absent in str(data["analysis"]["context"] + data["analysis"]["unclear"])


def test_ambiguous_trigger_not_promoted():
    for text in ("如果完成支付，是否应自动同步？", "当完成退款时，能否释放库存？", "待确认：是否在审批后释放库存？"):
        data = preview_text(text, False)
        assert not data["analysis"]["rules"]
        assert "模拟接收端" not in str(data["sheet"])


def test_directions_round_trip_without_changing_a_saved_sheet(api):
    client = api[0]
    value = preview(client, "仅待审批的退票单显示审批按钮。审批通过后释放占用的库存。", project_id=11)
    value["sheet"]["scenarios"][0]["expected"] = "人工补充，检查单号和交接后的实际状态"
    saved = save(client, value)
    newer = preview(client, "在详情页显示「退款」提示。", project_id=11)
    assert "模拟退款申请" not in str(newer["sheet"])
    assert read(client, saved["id"]).json()["sheet"] == value["sheet"]



@pytest.mark.parametrize(
    "word",
    [
        "高于或等于", "等于或超过", "等于或高于", "等于或大于", "大于或等于",
        "低于或等于", "小于或等于", "等于或低于", "等于或小于", "不多于",
    ],
)
def test_compound_equal_not_stripped(word):
    sheet = draft(f"单重{word}0.75千克时走常规渠道。")
    assert f"等值满足「{word}0.75千克」" in sheet["checks"]


@pytest.mark.parametrize("text,include,exclude", [
    ("不支持自动同步，只能手动同步到外部系统。", "模拟接收端", "手动与自动同步的交界"),
    ("审批通过后同步写入本地日志。", "日志", "接收端"),
    ("本期支持批量同步凭证至第三方平台，退款审批不在本次范围。", "接收端", "模拟退款"),
    ("本次只调整名称，把库存释放按钮改为“操作”。", "文案", "占用与释放"),
    ("只要票据尚未兑换或核销，即可撤销订单。", "撤销订单", "兑换后不手动核销"),
    ("票据完成兑换，前台自动核销。", "触发来源", "退款"),
    ("只增加「申请退款」按钮，点击跳到既有退款详情，不改流程。", "界面", "模拟退款"),
    ("按钮名调整为“确认退款”，用户点击确认时要发起退款。", "退款单", "库存"),
    ("退款金额不得超过 20 元。", "等值满足", "发起方与原文限制"),
    ("只显示配额总量，不支持修改库存配额。", "显示", "合计刚好"),
])
def test_holdout_directions(text, include, exclude):
    sheet = draft(text)
    assert include in directions(sheet) and exclude not in directions(sheet)


def test_several_precisions():
    sheet = draft("报价必须保留2位小数，税率保留 4 位小数。禁止自动改值。")
    assert "3 位" in directions(sheet) and "5 位" in directions(sheet)
    assert all("空值" not in x["expected"] for x in sheet["scenarios"])
    assert len(sheet["questions"]) == len({x["question"] for x in sheet["questions"]})


@pytest.mark.parametrize("text,action", [
    ("存在定金未付仍能申请退票的风险，优化后未支付定金禁止提交退票申请。", "退票"),
    ("定金未到账的订单不可出票。", "出票"),
    ("未缴清尾款时禁止办理入住。", "入住"),
    ("仅在全款支付成功后才允许发货。", "发货"),
    ("未付清车款不得交车。", "交车"),
    ("付款前禁止下载电子发票。", "下载"),
    ("订金尚未支付，不允许改签。", "改签"),
    ("用户未支付定金时不得提交退款申请。", "退款"),
])
def test_payment_state_is_a_precondition_not_an_instruction_to_collect(text, action):
    sheet = draft(text)
    methods = directions(sheet)
    assert "付款状态" in methods and action in methods and "已付" in methods and "未付" in methods
    assert any("放行" in q["question"] for q in sheet["questions"])
    assert "付款状态" in sheet["preparation"] and "受限" in sheet["checks"]
    assert not any(word in str(sheet) for word in ("全款与分阶段", "只改发起方", "一定放行", "模拟退款申请"))


@pytest.mark.parametrize("text", [
    "未支付定金的订单只显示待支付提示，不变更原有流程。",
    "本次只把提示改成「未付定金禁止退票」。",
    "只改按钮文案，未付定金禁止提交退票申请这句话不再显示。",
    "定金未付需要标红。禁止导出联系人手机号。",
    "付款成功后显示退款时间。",
    "用户提交申请只需支付定金。禁用自动生成发货单。",
    "未付定金的客户可在页面查看原申请。",
])
def test_single_payment_stage_does_not_imply_role_or_unrelated_permission(text):
    data = preview_text(text, False)
    assert all(x not in str(data["sheet"]) for x in ("全款与分阶段", "只改发起方", "切换付款状态"))


def test_role_split_and_standalone_permission_are_independent():
    sheet = draft("C端下单时付全款，B端先付定金。未付尾款不能发货。")
    assert "全款与分阶段" in directions(sheet)
    assert "切换付款状态" in directions(sheet)
    single = draft("客户支付定金后系统显示订单状态。")
    assert "全款与分阶段" not in directions(single)


@pytest.mark.parametrize("text,old,new", [
    ("订单金额从100元改为200元，老单保持原价。", "100", "200"),
    ("船票价格由 12.50 元上调至 15.00 元，历史订单仍按旧价。", "12.50", "15.00"),
    ("服务费从10元调整为0元，存量订单不变。", "10", "0"),
    ("套餐单价从20.00元改成15.30元。", "20.00", "15.30"),
    ("将柜台票价由88元调低至68元。", "88", "68"),
])
def test_price_change_rechecks_existing_orders_without_making_up_a_threshold(text, old, new):
    sheet = draft(text)
    assert "边界对照" not in directions(sheet)
    observations = [x for x in sheet["scenarios"] if "新旧订单" in x["label"]]
    assert len(observations) == 1
    prices = observations[0]["label"] + observations[0]["expected"]
    assert old + "元" in prices and new + "元" in prices
    assert "计价" in sheet["checks"] and "生效" in str(sheet["questions"])
    assert "改价前" in sheet["preparation"] and "旧单必定" not in prices


@pytest.mark.parametrize("text", [
    "本次只调整文案，提示“票价从12元改为18元”。",
    "只修改价格从100元改为200元这一行文案。",
    "付款金额不超过100元可自助修改，超过100元需审核。",
    "单价从100元改为200元是否合适？",
    "免运费门槛从100元改为200元。",
    "本次不调整价格从100元改为200元的逻辑。",
    "退款金额从100元改为200元，审批权限另行确认。",
])
def test_price_revision_has_no_authority_over_copy_thresholds_or_refunds(text):
    assert "新旧订单" not in str(preview_text(text, False)["sheet"])


def test_independent_rules_survive_price_change_and_version_number():
    sheet = draft("订单金额从100元改为200元，老单不变。补偿金不得超过20元。版本号 >= 2.10.3 才支持补录。")
    methods = directions(sheet)
    assert "新旧订单" in methods and "等值满足「不得超过20元」" in methods
    assert not any(value in methods for value in ("199.99", "200.01", "2.09", "2.11"))


@pytest.mark.parametrize("raw,lower,upper", [
    ("1,000.00", "999.99", "1000.01"),
    ("98,765", "98764.99", "98765.01"),
    ("1,234,567.89", "1234567.88", "1234567.90"),
])
def test_grouped_prices_propose_one_conditional_sample_set(raw, lower, upper):
    text = f"订单金额不超过 {raw} 元时自动审核。"
    sheet = draft(text)
    assert lower in directions(sheet) and upper in directions(sheet)
    assert raw in sheet["preparation"] and "分隔" in str(sheet["questions"])
    assert "千位" in sheet["checks"]
    assert not any(v in str(sheet) for v in ("等值满足", "等值不满足", "000.00、", "等值属于"))
    assert len([q for q in sheet["scenarios"] if "千位" in q["label"]]) == 1


@pytest.mark.parametrize("text", [
    "版本号不低于1,000.00时才能下载。",
    "按钮文案改为“超过 1,000.00 元需人工审核”。",
    "金额达到10,00.00元允许处理。",
    "订单金额小于-1,000元时禁止处理。",
    "金额不超过1,000元（不含1000元）时可办理。",
    "筛选项增加“不超过 1,000.00 元”。",
    "金额达到0,001元触发复核。",
    "金额大于1,000,00元时须手动审核。",
    "金额不超过1，000元时应提示。",
])
def test_grouped_samples_do_not_reinterpret_ambiguous_values(text):
    sheet = preview_text(text, False)["sheet"]
    assert not any(v in str(sheet) for v in ("千位", "999.99", "等值满足", "等值不满足", "000.00、"))


@pytest.mark.parametrize("prefix", ["当前", "原来", "此前", "原订单"])
def test_replaced_refund_direction_does_not_create_a_second_positive_branch(prefix):
    text = f"{prefix}尾款退款由经销商发起，本次改为经销商不得主动发起尾款退款。"
    data = preview_text(text, False)
    assert "不得主动发起尾款退款" in str(data["analysis"]["rules"])
    assert "受限" in directions(data["sheet"])
    assert "模拟退款申请" not in directions(data["sheet"])
    assert all(line in text for lines in data["analysis"].values() for line in lines)


def test_refund_replacement_keeps_explicit_exception_and_subject():
    data = preview_text("原先经销商可申请退款，现改为经销商不得主动发起退款。财务审核通过后允许总部发起退款。", False)
    sheet = data["sheet"]
    assert "受限" in directions(sheet) and "模拟退款申请" in directions(sheet)
    assert "原先经销商可申请退款" in data["analysis"]["context"]
    original = draft("对原订单办理退款时，需保留订单关联。")
    assert "模拟退款申请" in directions(original)



@pytest.mark.parametrize("text", [
    "已付款的订单支持下载电子票；受限用户禁止查看历史退款。",
    "未支付定金只显示提示；禁止跨站领取电子票。",
    "支付成功后可办理入住，游客姓名不能重复。",
    "不改押金状态。仅展示未支付前禁止下载的提示。",
])
def test_unrelated_restrictions_do_not_turn_a_payment_description_into_a_gate(text):
    assert "切换付款状态" not in str(preview_text(text, False)["sheet"])


def test_old_permission_in_a_different_sentence_is_not_removed_by_a_new_limit():
    # 两项独立规则，第二句不能撤回第一句。
    text = "原订单需由总部发起退款。本次改为经销商不得主动发起尾款退款。"
    sheet = draft(text)
    assert "模拟退款申请" in directions(sheet) and "受限" in directions(sheet)


@pytest.mark.parametrize("text", [
    "退款金额小于100元时免审，达到100元需主管审批。",
    "订单退款金额大于等于100元需主管审批，小于100元无需审批。",
    "甲票退款金额小于100元免审，乙票退款金额大于等于100元必须审批。",
    "原单退款不超过50元无需审核。",
    "单价从50元改为80元时必须重新审批。",
])
def test_amount_controls_approval_path_not_whether_a_refund_is_paid(text):
    sheet = draft(text)
    assert "审批路径" in directions(sheet) and "审批记录" in sheet["checks"]
    assert not any(k in str(sheet) for k in ("模拟退款申请", "发起方与原文限制", "新旧订单", "一定出款"))


def test_approval_path_preserves_explicit_money_transfer_and_other_roles():
    sheet = draft("退款金额达到100元需主管审批。审批通过后系统自动退款。经销商不得主动发起退款。")
    assert all(k in directions(sheet) for k in ("模拟退款申请", "审批路径", "发起方与原文限制"))


def test_condition_can_control_visibility_but_quoted_numbers_are_not_thresholds():
    sheet = draft("仅在订单金额小于100元时显示优惠券按钮。提示语改为「单笔超过 500 元需审批」。")
    assert "等值不满足「小于100元」" in directions(sheet)
    assert "499.99" not in directions(sheet) and "审批路径" not in directions(sheet)


@pytest.mark.parametrize("separator", ["。", "，", "；", "、"])
def test_each_price_change_keeps_its_own_old_and_new_amounts(separator):
    sheet = draft(f"成人票价从128元调整至138元{separator}儿童票价从68元调整至78元。")
    assert sheet["preparation"].count("改价前") == 1 and sheet["checks"].count("计价依据") == 1
    assert "边界对照" not in directions(sheet)
    prices = [q["label"] for q in sheet["scenarios"] if "新旧订单" in q["label"]]
    assert len(prices) == 2
    assert all(v in prices[0] for v in ("128", "138", "成人"))
    assert all(v in prices[1] for v in ("68", "78", "儿童"))


def test_distinct_payment_methods_do_not_need_a_specific_word_order():
    sheet = draft("C端全款支付，B端先交定金。")
    assert "全款与分阶段" in directions(sheet)


def test_many_price_changes_keep_full_input_without_claiming_all_were_listed():
    text = "，".join(f"{name}票价从88元改为98元" for name in "甲乙丙丁戊己庚辛")
    sheet = draft(text)
    assert len([s for s in sheet["scenarios"] if "新旧订单" in s["label"]]) == 4
    assert "补齐" in sheet["checks"] and "辛票价" in sheet["checks"]


@pytest.mark.parametrize("text", [
    "资料未交接，不得提交审批。",
    "会员已付费，企业未交年报不能提交审批。",
    "员工离职时未交工牌不能提交办理申请。",
    "未缴病历资料不能提交发票申请。",
    "待交文件的员工禁止下载离职证明。",
    "未交设备的用户不得办理注销。",
])
def test_handover_language_has_no_payment_precondition(text):
    sheet = draft(text)
    assert "付款状态" not in str(sheet) and "到账回执" not in str(sheet)


@pytest.mark.parametrize("text", [
    "定金未到账，不能提交退票申请。",
    "未交定金不能申请退票。",
    "未缴费禁止下载。",
    "尾款未付清，仍不得取件。",
    "未缴纳押金不可办理入住。",
])
def test_money_object_keeps_the_payment_gate(text):
    assert "切换付款状态" in directions(draft(text))


def test_number_separator_does_not_turn_review_rule_into_money_transfer():
    sheet = draft("退款金额不超过1,000.00元无需审批。")
    assert "千位" in directions(sheet) and "审批路径" in directions(sheet)
    assert "模拟退款申请" not in str(sheet) and "发起方与原文限制" not in str(sheet)
