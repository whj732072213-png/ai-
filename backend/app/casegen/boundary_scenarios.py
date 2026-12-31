"""从单位、比较方向和作用范围构造数值对照，未声明的区间结果保留给人工判定。"""
import operator
from collections.abc import Iterator
from datetime import datetime, timedelta
from decimal import Decimal

from app.casegen.scenario import Example
from app.requirement import observable
from app.requirement.decision_terms import HoldingLimit, IntegerRange, UploadLimit, holding_limit, integer_range, upload_limit

_COMPARE = {"<": operator.lt, "<=": operator.le, ">": operator.gt, ">=": operator.ge}


def _step(bound: Decimal, unit: str) -> Decimal:
    step = Decimal("0.01") if unit == "元" else Decimal(1)
    return min(step, Decimal(1).scaleb(bound.as_tuple().exponent)) if unit in ("元","天","小时") else step


def comparison_samples(op: str, bound: Decimal, unit: str, *, step: Decimal | None = None) -> Iterator[tuple[Decimal, str, bool]]:
    step = step if step is not None else _step(bound, unit)
    bound = bound.quantize(step)
    for value, label in [(bound-step, "低于阈值"), (bound, "等于阈值"), (bound+step, "高于阈值")]:
        if value >= 0:
            yield value, label, _COMPARE[op](value, bound)


def _scalar(raw: str, rule: observable.Limit) -> Iterator[Example]:
    field, op, bound, unit = rule
    step = _step(bound,unit)
    bound = bound.quantize(step)
    setup = (f"在隔离环境锁定「{field}」的适用对象、周期及其他条件，保留初始明细。"
             f"以 {step} {unit} 为演练步长，每次恢复初态。")
    for value, label, ok in comparison_samples(op, bound, unit):
        yield Example(
            f"{field} · {label} {value} {unit}", "boundary", setup,
            {"核对项": field, "输入": str(value), "单位": unit, "阈值": str(bound), "比较": op},
            [f"使「{field}」本次校验的实际值为 {value} {unit}。按原文的业务范围办理并记录返回。",
             f"重新查询同一对象的有效明细，独立计算实际值，与 {bound} {unit} 比较，复核是否含等号。"],
            raw, f"{value} {unit} {'满足' if ok else '不满足'}原文的数值限制。" +
            ("不应被该限制误拦，其他条件另核对。" if ok else "原输入不能按满足本条限制处理，具体提示与纠正方式另记。"),
        )


def _carry(raw: str, subject: str, amount: str, unit: str, month: str, day: str, clock: str) -> Iterator[Example]:
    limit = int(amount)
    month, day = int(month), int(day)
    hour, minute = map(int, clock.split(":"))
    year = 2024 if (month, day) == (2, 29) else 2026
    end = datetime(year, month, day) + timedelta(hours=hour, minutes=minute)
    label = f"{month} 月 {day} 日 {clock}"
    setup = f"使用独立的 {year} 年演练账户和可控业务时钟，确认时区。记录{subject}初值，隔离其他增减和跨年度任务。"
    for value in (limit-1, limit, limit+1):
        carried = min(limit, value)
        expired = value - carried
        yield Example(
            f"未用{subject} {value} {unit}的结转与失效", "boundary", setup,
            {"演练年度": year, "原有": value, "结转": carried, "失效": expired,
             "单位": unit, "截止时刻": end.isoformat(timespec="minutes")},
            [f"在截止前设置未用{subject} {value} {unit}。上限为 {limit} {unit}，保留原有余额及明细。",
             f"让模拟时钟依次经过 {label} 的前一刻、到点和后一刻，核对失效记录。进入次年后另查结转余额。"],
            raw, (f"次年可结转 {carried} {unit}。超出 {expired} {unit} 应在 {label} 自动失效并生成失效记录。"
                  if expired else f"未超过上限，{value} {unit} 可全部结转到次年，不应因本条上限产生失效扣减。"),
        )


def _clamp(raw: str, field: str, scope: str) -> Iterator[Example]:
    setup = (f"在隔离环境读取按{scope}配置的上下限。示例中{scope}甲下限 100、上限 200，{scope}乙下限 40、上限 80。"
             "先核对实际参数，参数不同时等距替换对照值。")
    for value, label in [(99, "低于下限"), (100, "等于下限"), (150, "位于区间内"), (200, "等于上限"), (201, "高于上限")]:
        data = {scope: "甲", "输入": value, "下限": 100, "上限": 200}
        if value < 100 or value > 200:
            actual = 100 if value < 100 else 200
            data["执行值"] = actual
            outcome = f"{field}{label}，应按 {actual} 执行。核对取值和参数来源。"
        else:
            outcome = f"{field}{label}，不触发严格低于下限、高于上限这两条分支。记录实际计算，不推定其他规则。"
        yield Example(
            f"{field} {value} · {label}", "boundary", setup, data,
            [f"选定{scope}甲，在同一参数版本将{field}设为 {value}，执行试算并保留明细。",
             "从独立配置记录读取适用上下限，核对试算使用的参数及实际执行值。"],
            raw, outcome,
        )
    yield Example(
        f"保持{field}不变，切换{scope}核对参数", "boundary", setup,
        {"固定输入": 99, "甲范围": [100, 200], "乙范围": [40, 80]},
        [f"用相同{field} 99 分别在{scope}甲和{scope}乙试算，独立读回各自配置的上下限。",
         f"再从{scope}乙切回{scope}甲，按对象及参数版本核对计算明细。"],
        raw, f"同一{field}在{scope}甲低于下限，按 100 执行。在{scope}乙高于上限，按 80 执行。切回后仍按甲的参数。",
    )


def _length_examples(raw: str, bounds: IntegerRange) -> Iterator[Example]:
    field = bounds.text_field
    lo, hi, action = bounds.low, bounds.high, bounds.action
    for n in sorted({lo - 1, lo, (lo + hi) // 2, hi, hi + 1}):
        if n < 0:
            continue
        sample = f"连续 {n} 个小写 a" if n else "空文本"
        result = (f"长度 {n} 在含首尾的范围内，不能单因该长度拦截。其他校验单独核对。"
                  if lo <= n <= hi else f"长度 {n} 超出范围，应禁止{action}。")
        yield Example(
            f"{field} · 输入长度 {n} 后{action}", "boundary",
            "在隔离环境先确认小写 a 计为一位，固定其他校验条件。每轮还原记录并保存原值。",
            {"字段": field, "输入": "a" * n, "长度": n, "区间下限": lo, "区间上限": hi},
            [f"向{field}填入{sample}，记录实际保留的长度和计数提示，尝试{action}。",
             f"对照送出内容与原始输入，检查是否被截断。重新打开记录回查{field}，核对{lo} 至 {hi} 的限制。"],
            raw, result, "中文、组合字符和空格如何计数？按字节、字符还是其他单位计算？" if n == lo else "",
        )


def _upload_examples(raw: str, limit: UploadLimit) -> Iterator[Example]:
    field, unit, count, action = limit.field, limit.unit, limit.count, limit.action
    for n in range(max(1, count - 1), count + 2):
        markers = [f"QA-{i:03d}" for i in range(1, n + 1)]
        overflow = n > count
        start = (f"先选 {count} {unit}{field}并记录已选清单，再在同一次{action}中加选 {markers[-1]}。"
                 if overflow else f"在同一次{action}中选择 {n} {unit}{field}，记录每项的处理结果。")
        question = ""
        result = f"共 {n} {unit}{field}，数量未超过上限，不能单因数量拦截。其他限制单独核对。"
        if overflow:
            if limit.overflow == "keep_warn":
                result = f"提示数量超限，原先 {count} {unit}{field}全部保留且与选入时的内容一致。"
                question = "新增项如何处理，何时可以继续上传？"
            elif limit.overflow == "block":
                start = f"在同一次{action}中选择 {n} {unit}{field}，尝试上传。核对实际提交的文件与模拟接收端的清单。"
                result = f"单次共 {n} {unit}，超过上限 {count} {unit}，禁止上传这组超限文件。"
            else:
                result = f"第 {n} {unit} {markers[-1]} 被拒绝，原先 {count} {unit}{field}全部保留且与选入时的内容一致。"
        yield Example(
            f"{action}{field} · 第 {n} {unit}的处理", "boundary",
            "在隔离环境使用格式和大小均有效的合成文件，文件名和内容分别带同一标记。每轮从空清单开始。",
            {"尝试数量": n, "单次上限": count, "样本标记": markers},
            [start, "按标记逐一对比清单与文件内容，核实原项有无被替换或遗漏，保留操作前后的清单和提示。"],
            raw, result, question,
        )


def _integer_examples(raw: str, bounds: IntegerRange) -> Iterator[Example]:
    field, low, high, action = bounds
    setup = f"准备一条可独立{action}的隔离记录。固定其他字段，记录原值，每次尝试前恢复初态。"
    values = [low - 1, low, Decimal(low) + Decimal("0.5")]
    if low + 1 < high:
        values.append((low + high) // 2)
    values.extend([high, high + 1])
    for value in values:
        if low <= value <= high and value == int(value):
            expected = f"{value} 满足含首尾的整数范围，不应因本条件被拦截。其他条件另行核对。"
        else:
            reason = "不是整数" if value != int(value) else "超出范围"
            expected = f"{value} {reason}，应禁止{action}。核对是否把原输入错误改为有效值后写入。"
        yield Example(
            f"{field} · 输入 {value} 后{action}", "boundary", setup,
            {"核对项": field, "输入": str(value), "区间下限": low, "区间上限": high},
            [f"将「{field}」设为 {value}，尝试{action}，留存输入和实际送出的值。若输入被拦截，记录拦截位置。",
             f"重新打开同一记录，与原值对照。核对是否为整数并满足 {low} ≤ {field} ≤ {high}。"],
            raw, expected,
        )


def _holdings(raw: str, cap: HoldingLimit) -> Iterator[Example]:
    actor, action, resource, unit, limit = cap
    setup = (f"在隔离环境给两名{actor}准备各自的合成记录。另备一笔已归还记录作对照。"
             "确认可用量和其他条件都满足，每次从独立快照开始。")
    for active in (limit - 1, limit):
        total = active + 1
        result = (f"本次申请合计 {active} + 1 = {total} {unit}，未超过同时{action}上限。其他办理条件另核对。"
                  if total <= limit else f"同一{actor}同时{action}的{resource}不得超过 {limit} {unit}，"
                  f"不能出现 {total} {unit} 同时生效的记录。")
        yield Example(
            f"{actor}已有 {active} {unit}{resource} · 再{action} 1 {unit}", "boundary", setup,
            {"当前未归还": active, "本次新增": 1, "单位": unit, "同时持有上限": limit},
            [f"按{actor}甲的标识回查未归还的{resource}，核实为 {active} {unit}，排除已归还记录和乙的记录。",
             f"甲再尝试{action} 1 {unit}，保留回执。逐笔回查实际生效时间和归还状态，复算同一时刻仍占用的总量。"],
            raw, result,
        )


def boundary_examples(raw: str) -> Iterator[Example]:
    text = observable.compact(raw)
    if observable.invalid_calendar(text):
        return
    if bounds := integer_range(raw):
        yield from (_length_examples(raw, bounds) if bounds.text_field else _integer_examples(raw, bounds))
    elif limit := upload_limit(raw):
        yield from _upload_examples(raw, limit)
    elif cap := holding_limit(raw):
        yield from _holdings(raw, cap)
    elif scalar := observable.limit(text):
        yield from _scalar(raw, scalar)
    elif carry := observable.carry(text):
        yield from _carry(raw, *carry.groups())
    elif scope := observable.clamp(text):
        yield from _clamp(raw, *scope.groups())
