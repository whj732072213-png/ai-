"""带明确字段、入口与数据范围的表单检查。金额示例只复算差额，不补写计费规则。"""
import re
from collections.abc import Iterator
from decimal import Decimal
from unicodedata import normalize

from app.casegen.scenario import Example
from app.requirement.preparation import _mask
from app.requirement.preparation_examples import approval_amount

_DECISION = re.compile(r"根据(?:审核|审批)结论(?:点击|选择)(?:底部)?「(驳回退款申请|拒绝退款)」或「(同意并退款|通过并退款)」")
_FORM = re.compile(
    r"(?:必填校验:)?若(?:左侧)?已选中(?:具体)?[\w]{1,12},弹窗(?:将)?自动带出当前([\w]{1,10});"
    r"若(?:左侧)?停留在「全部\1」,(?:则)?须在弹窗内手动必选「\1」;填写必填的?「([\w]{1,14})」"
    r"(?:\(建议(?:标明|标注|注明)[^()]{1,100}\))?;?"
)
_SNAPSHOT = re.compile(
    r"按航段独立维护当前(?:选中|所选|选定)航次的([\w/、]{0,24}票价),保存后作为本航次独立价格快照\(不受后续模板改动影响\)"
)
_CHANNELS = re.compile(
    r"(?:预期结果:)?在「维护配额」或「价格政策」点击「保存」后,修改仅对当前(?:选中|所选|选定)航次"
    r"(?:即时|立即)生效,分销端及代客下单立即可见(?:最新)?可售余房与报价"
)


def _amount(raw: str) -> Iterator[Example]:
    setup = ("在隔离环境准备申请额 100.00 元的待审核单。按已确认的计费规则找出能得到示例核准额的样本，"
             "没有相应数据时先核对配置，不假设固定扣费比例。")
    yield Example(
        "核准退款金额留空", "negative", setup, {"申请额": "100.00", "核准额": None},
        ["先填妥其他字段，将核准退款金额留空，尝试提交审核，记录必填提示。",
         "重新打开同一申请，回查审核状态和资金流水，检查有无提前写入。"],
        raw, "核准退款金额必填，留空应阻止审核提交，不能产生有效审核结果。",
    )
    for approved in ("80.00", "100.00"):
        difference = abs(Decimal("100.00") - Decimal(approved))
        relation = "低于" if difference else "等于"
        yield Example(
            f"核准金额{relation}申请额的差异提示", "positive" if difference else "boundary", setup,
            {"申请额": "100.00", "核准额": approved, "差额绝对值": str(difference)},
            [f"打开核准金额应为 {approved} 元的样本。按计费明细独立复算后核对系统自动计算的核准额。",
             "将核准额与申请额 100.00 元做差，检查差异提示，再切换记录核对有无残留数值。"],
            raw, f"核准额应为 {approved} 元，差异的绝对值为 {difference} 元。提示内容应与实际差异一致。",
        )


def _decisions(raw: str, reject: str, accept: str) -> Iterator[Example]:
    for button in (reject, accept):
        state = "同意" if button == accept else "驳回"
        yield Example(
            f"{state}结论对应的退款操作", "state_transition",
            "用模拟收退环境准备两笔独立待审核申请，核准金额等其他条件相同，保存申请和资金流水初态。",
            {"审核结论": state, "按钮": button},
            [f"选择结论为{state}的样本，核对底部按钮，点击「{button}」一次，保存申请标识与页面回执。",
             "重开申请，分别查审核记录、退款单和模拟账本。区分选择的动作与最终出款结果。"],
            raw, f"{state}结论应对应「{button}」，记录实际触发的动作并核对是否误走另一分支。",
            "退款何时入账、失败如何处理？" if button == accept else "驳回后允许重提吗？",
        )


def _selection(raw: str, entity: str, field: str) -> Iterator[Example]:
    setup = f"准备不同编号的{entity}甲、乙及两份清单快照。除本项指定字段外，其他必填值都已准备好。"
    yield Example(
        f"选中单个{entity}后检查弹窗默认值", "positive", setup,
        {"选中": entity + "甲", "对照": entity + "乙"},
        [f"选中{entity}甲后打开新增弹窗，不操作{entity}字段，记录自动带出的名称和标识。",
         f"关闭弹窗，改选{entity}乙后重开，逐次与左侧选中的标识核对。"],
        raw, f"弹窗应自动带出当前选中的{entity}，第二次显示乙，不能沿用甲。",
    )
    yield Example(
        f"全部{entity}视图中手动必选", "negative", setup,
        {"选中": "全部" + entity, "弹窗选择": None, field: "演练甲"},
        [f"先在单选甲时打开弹窗再关闭。切换到全部{entity}重开，填写{field}，不选{entity}尝试保存。",
         f"回查甲乙清单，再手选{entity}乙并重试，核对弹窗提示和实际归属。"],
        raw, f"全部{entity}下须手动必选{entity}，未选不能保存到任何对象。选定后不应再因该项缺失被拦截。",
    )
    yield Example(
        f"{field}留空与补填", "negative", setup, {"手动选择": entity + "乙", field: None},
        [f"手动选定{entity}乙，将{field}留空并尝试保存，记录提示。",
         f"填入有效{field}后重试，回到清单核对标识、填写内容及实际所属{entity}。"],
        raw, f"{field}必填。空值不能生效，补齐后不应再报该项缺失。提示性示例不限定可填内容。",
    )


def _snapshot(raw: str, price: str) -> Iterator[Example]:
    setup = f"在隔离环境准备同模板的航次甲乙，甲含两个航段，固定同一票种和计价单位，记录{price}快照。"
    for change in (False, True):
        data = {"航段原价": 120, "保存价": 130, "相邻航段": 160}
        steps = [f"在航次甲只修改第一航段的{price}，从 120 改为 130 后保存，记下快照标识。"]
        if change:
            data["模板改后"] = 180
            steps.append("再将模板同项价格改为 180 并保存，不主动重新套用模板。")
        steps.append("重开航次甲，按票种比较保存航段与另一个航段的价格快照。再核对同模板的乙航次，区分独立定价与模板联动。")
        yield Example(
            "后续模板调价与已保存快照" if change else "分航段独立保存票价", "state_transition" if change else "positive",
            setup, data, steps, raw,
            "模板价格变更后，甲的第一航段快照仍为 130，保持不变。" if change else
            "第一航段快照为 130，第二航段原价 160 不变。按航次核对保存的范围。",
        )


def _channels(raw: str) -> Iterator[Example]:
    for page, field, before, after in [("维护配额", "可售余房", 8, 7), ("价格政策", "报价", 120, 130)]:
        yield Example(
            f"{page}保存后双入口核对{field}", "state_transition",
            "准备同一房型的甲乙两个航次，隔离其他操作和在途占用。用独立配置算出目标值，并保留两入口快照。",
            {"修改": "航次甲", "对照": "航次乙", "字段": field, "原值": before, "目标值": after},
            [f"选中甲航次，在「{page}」只变更影响{field}的一项设置，点击保存并记录成功时刻。",
             "立即分别从分销端和代客下单重新查询两航次，按房型对照可售余房、报价和生效时间。"],
            raw, f"两入口均应立即可见甲航次的{field}由 {before} 变为 {after}，未改动的其他航次保持不变，按对照航次乙的原值复查。",
        )


def form_examples(raw: str) -> Iterator[Example]:
    value = re.sub(r"\s+", "", normalize("NFKC", raw))
    if selection := _FORM.fullmatch(value):
        yield from _selection(raw, *selection.groups())
    elif snapshot := _SNAPSHOT.fullmatch(value):
        yield from _snapshot(raw, snapshot[1])
    elif _CHANNELS.fullmatch(value):
        yield from _channels(raw)
    elif decision := _DECISION.fullmatch(value):
        yield from _decisions(raw, *decision.groups())
    elif (";" not in value and approval_amount(raw, _mask(raw))
          and not re.search("[:？?]|禁止|不允许|不得|非必填|无需|不必填|非自动|不自动|未自动|仅显示|只读|只改|文案", value)):
        yield from _amount(raw)
