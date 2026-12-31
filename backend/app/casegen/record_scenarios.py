"""用合成记录核对输入、快照、金额和时钟。演练值不定义实际接口类型和有效期限。"""
import re
from collections.abc import Iterator
from decimal import Decimal

from app.casegen.scenario import Example
from app.requirement.contract_intent import Schema, schema
from app.requirement.source_scope import compact

_RECORD = re.compile(
    r"(\w{1,10}(?:单|记录|日志|台账|档案))(?:需|应|必须|需要)记录"
    r"(\w{1,18}(?:、\w{1,18}){0,12}[、与和及]\w{1,18})"
)
_UNSUPPORTED = re.compile(r"^(?:不|未|非|并不|无须|没有|暂)|禁止|可能|已不|无需|不再|不必|并非|计划|旧版|条件|未定|若|如果|只有|除非|或|排除|不应")
_PROTECTED = re.compile(r"令牌|密钥|凭据|密码|口令|私钥|身份证号|secret|passw(?:or)?d|token|api_?key", re.I)
_TOTAL = re.compile(
    r"(?:各项|明细)金额(?:之和|合计)必须等于(?:展示的|显示的)?(\w{1,12}(?:总额|合计)),"
    r"(?:不允许|不得)出现明细与合计不一致"
)
_COUNTDOWN = re.compile(
    r"(\w{1,12}(?:台|页|区|页面))展示(\w{0,14}剩余\w{0,8}时间)[，,]\s*精确到秒[，,]\s*格式为\s*[“「\"]"
    r"((\w{1,18}时间[ \t　]*)(\d{2})[:：]([0-5]\d))[”」\"]"
)
_CLOCK = re.compile(
    r"(\w{0,8}倒计时)以服务端返回的(超时|截止|到期)时间为基准,前端本地递减,"
    r"每([1-9]\d{0,3})秒向服务端校准一次(?:,避免因客户端时间被修改导致倒计时失真)?"
)


def _value(name: str, i: int):
    if name.startswith("是否"):
        return True
    if name.endswith("IP"):
        return "192.0.2.10"
    if name.endswith("日期"):
        return "2026-06-05"
    if name.endswith("时间"):
        return "2026-06-05 10:15:00"
    if name.endswith("金额"):
        return "100.00"
    if name.endswith("快照"):
        return {"样本": "版本甲", "值": "10.00"}
    if name.endswith(("号", "编码", "标识")):
        return f"QA-{i:03d}"
    return f"演练{name}甲"


def _inputs(keys) -> dict:
    return {field: _value(field, i) for i, field in enumerate(keys, 1)}


def _accept(raw: str, spec: Schema) -> Iterator[Example]:
    subject, fields = spec
    values = _inputs(fields)
    setup = (f"准备{subject}对应的隔离环境、有效的合成记录和可查看接收结果的测试通道。"
             "按实际接口格式替换演练值，禁用真实扣款和外部发送。")
    yield Example(
        f"{subject}的 {len(fields)} 项输入逐项核对", "positive", setup,
        {"输入": values, "字段数": len(fields)},
        [f"按{subject}的格式填好{'、'.join(fields)}，保存提交前的值。发送一次请求并记录关联标识。",
         f"用同一标识回查接收端记录，按字段逐项比对名称和值，检查丢项、错位和串单。"],
        raw, f"{subject}应能接收上述 {len(fields)} 项输入。仅核对接收结果，后续业务状态另查。",
        "各项的类型、取值范围、缺省和缺项时怎样处理？",
    )
    for flag in [field for field in fields if field.startswith("是否")]:
        yield Example(
            f"{subject}的“{flag}”开关对照", "positive", setup,
            {"变更字段": flag, "取值": [True, False], "固定输入": {k: v for k, v in values.items() if k != flag}},
            [f"对同一份初始数据做两次独立演练。每次恢复初态，仅把“{flag}”分别设为是和否，记录实际请求值。",
             f"按请求标识分别查询接收结果，对照“{flag}”的输入与读回值，核对其他字段有无意外改变。"],
            raw, f"{subject}应能接收“{flag}”的两种取值。核对关掉开关后该值是否丢失，另记后续处理。",
        )


def _record(raw: str, subject: str, fields: list[str]) -> Iterator[Example]:
    setup = (f"使用隔离环境和模拟业务通道，准备两份可区分的{subject}。按已配置格式替换示例，"
             "锁定演练时钟，保存操作前原始数据。只核对获准查看的字段。")
    values = _inputs(fields)
    yield Example(
        f"{subject}的 {len(fields)} 个记录字段", "positive", setup,
        {"原始值": values},
        [f"通过正常流程产生第一份{subject}，留存业务标识，逐项记录{'、'.join(fields)}的实际来源值。",
         f"切换到第二份{subject}，再按第一份标识独立查询。对照原始值逐项核对实际留存信息，区分展示脱敏与存储缺失。"],
        raw, f"{subject}应记录{'、'.join(fields)}，按同一标识逐项回查。",
    )
    for name in [x for x in fields if x.endswith("快照")]:
        yield Example(
            f"变更来源后重查{subject}的{name}", "state_transition", setup,
            {"原始快照": values[name], "后续值": {"样本": "版本乙", "值": "12.00"}},
            [f"建立{subject}并留存{name}。不修改原单，仅修改上游来源数据为版本乙，生成独立对照记录。",
             f"先确认来源已改变，再按两份标识分别回查{name}，逐项比对原始快照和新来源。"],
            raw, f"原{subject}的{name}应保留其记录时的值，不能因上游修改而变成新数据。",
        )


def _money(raw: str, total: str) -> Iterator[Example]:
    parts = ["8.17", "1.83"]
    correct = sum(Decimal(x) for x in parts)
    for cents, label in [(0, "合计相等"), (-1, "少一分"), (1, "多一分")]:
        candidate = correct + Decimal(cents) / 100
        yield Example(
            f"{total}与明细 · {label}", "negative" if cents else "positive",
            "使用隔离账本及可控的展示输入。固定两条明细及其标识，单位按元演练，不进行真实扣款或退款。",
            {"明细": list(parts), "候选合计": str(candidate), "单位": "元"},
            [f"在模拟通道设置两项明细为 {parts[0]} 元、{parts[1]} 元，候选合计为 {candidate} 元。读取{total}。",
             f"按分逐项相加后换回元，与展示值独立比对。记录本次候选值相对正确合计的差异（{label}）。"],
            raw, f"{total}必须与明细之和 {correct} 元一致。" +
            (f"不能把相差一分的 {candidate} 元作为一致的合计展示。" if cents else "核对两项都参与求和。"),
        )


def _countdown(raw, surface, field, sample, label, mm, ss):
    current = int(mm)*60 + int(ss)
    if not current:
        return
    next_time = label + f"{(current-1)//60:02d}{sample[-3]}{(current-1)%60:02d}"
    yield Example(
        f"{surface}的{field}秒级显示", "boundary",
        "固定测试时钟、返回时间和业务对象。用原文中的显示值构造剩余时间。计时从已显示的整秒开始。",
        {"初始剩余秒数": current, "推进秒数": 1, "显示示例": sample},
        [f"将剩余时间设置为 {current} 秒，打开{surface}，逐字比对展示格式和“{sample}”。",
         f"推进隔离时钟 1 秒，重新读取{field}，比对 {next_time} 对应的分钟和秒值，检查前导零和借位。"],
        raw, f"{surface}展示的{field}精确到秒，显示格式按原文核对。分别对照两次读数。",
        "归零时显示什么，倒计时何时停止？" if current == 1 else "",
    )


def _clock(raw: str, subject: str, kind: str, literal: str) -> Iterator[Example]:
    n = int(literal)
    remaining = max(n*3, 600)
    setup = ("准备可暂停和逐秒推进的隔离时钟、模拟服务端和独立的客户端时间源。"
             "只在演练页面改变模拟值，不调整真实设备。核实首次校准起点。")
    yield Example(
        f"{subject}从服务端{kind}时间起算", "positive", setup, {"起始剩余秒数": remaining, "虚拟时钟": True},
        [f"让模拟服务端返回晚于基准时刻 {remaining} 秒的{kind}时间。记录返回值和客户端初始{subject}。",
         f"前端运行 1 秒，记录本地递减值。按服务端时间独立计算剩余时长，比对显示结果与校准请求。"],
        raw, f"{subject}的基准来自服务端返回的{kind}时间，前端在本地递减。核对起始值和递减方向。",
    )
    probes = [n-1, n, n+1, 2*n]
    yield Example(
        f"{subject}的 {n} 秒校准间隔", "boundary", setup,
        {"观测秒数": probes, "起始剩余秒数": remaining},
        [f"保持页面在前台。分别在第 {'、'.join(map(str, probes))} 秒记录{subject}和校准请求。",
         "回查服务端请求记录，按业务对象和时间戳逐次核对校准间隔，区分首次取值、正常校准与重试。"],
        raw, f"前端每 {n} 秒向服务端校准一次。对照两个周期的请求与显示值。",
        "首次校准从何时起算？允许的调度误差是多少？",
    )
    for shift in [-120, 120]:
        yield Example(
            f"{subject}与客户端偏移 {shift:+d} 秒", "recovery", setup,
            {"客户端偏移秒数": shift, "起始剩余秒数": remaining, "校准周期秒数": n},
            [f"记录同一业务对象的{kind}时间。保持服务端时钟不变，仅修改本地模拟客户端时间，偏移 {shift:+d} 秒。",
             f"继续推进两端的演练时钟，跨过下一次校准。对照服务端的剩余时间，记录校准前后{subject}偏差。"],
            raw, f"校准后的{subject}仍以服务端{kind}时间为准，不因客户端时钟偏移而改变该基准。",
        )


def record_examples(raw: str) -> Iterator[Example]:
    text = compact(raw)
    if _UNSUPPORTED.search(text) or _PROTECTED.search(text):
        return
    if spec := schema(raw):
        yield from _accept(raw, spec)
    elif m := _RECORD.fullmatch(text):
        fields = m[2].split("、")
        # 只在枚举尾部拆一次并列词，“金额总和”“数量总和”是完整字段。
        if tail := re.fullmatch(r"(.+)(?:与|及|(?<!总)和)(.+)", fields[-1]):
            fields[-1:] = tail.groups()
        if len(fields) >= 2 and len(set(fields)) == len(fields):
            yield from _record(raw, m[1], fields)
    elif m := _TOTAL.fullmatch(text):
        yield from _money(raw, m[1])
    elif m := _COUNTDOWN.fullmatch(raw):
        yield from _countdown(raw, *m.groups())
    elif m := _CLOCK.fullmatch(text):
        yield from _clock(raw, *m.groups())
