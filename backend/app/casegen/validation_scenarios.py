"""按完整条件清单逐个改变一个输入，保留共用前提与失败后果。"""
import re
from collections.abc import Iterator
from datetime import date, timedelta

from app.casegen.scenario import Example
from app.requirement.semantic_review import mandatory_nodes, validation_span


def _node_checks(raw: str) -> Iterator[Example]:
    rule = mandatory_nodes(raw)
    if not rule or not rule.nodes:
        return
    flow, nodes, action = rule
    setup = f"在隔离环境建立独立的{flow}实例，核对所有必经节点和办理权限，保留办理前状态。"
    for missing in [*nodes, None]:
        done = [name for name in nodes if name != missing]
        state = f"单独保留{missing}未完成" if missing else "完成全部节点"
        check = (f"{missing}未完成时不得{action}。回查最终状态及生效记录，确认没有绕过该节点。"
                 if missing else f"全部节点已完成，不应再因缺少这些节点而阻止{action}。其他限制另记。")
        yield Example(
            f"{flow} · {state}", "negative" if missing else "positive", setup,
            {"未完成节点": missing or "无", "已完成节点": done},
            [f"逐项完成{'、'.join(done)}，{state}。重开流程，独立核对每个节点的实际状态。",
             f"尝试{action}并记录提示，离开页面后按同一流程编号回查最终状态和办理记录。"],
            raw, check,
        )


def _violations(condition: str) -> Iterator[tuple[str, str, str]]:
    """返回要变动的字段、样本名称和设置方式。没有可构造的反例时不猜测。"""
    if m := re.fullmatch(r"(.{1,20})存在且状态为生效", condition):
        yield m[1], m[1] + "不存在", f"使用在目录中查不到的{m[1]}标识"
        label = m[1].removesuffix("单元")
        yield m[1], label + "失效", f"改用确实存在但已失效的{m[1]}，对照生效区间"
    elif m := re.fullmatch(r"(.{1,24})在(.{1,18})中存在", condition):
        yield m[1], m[1] + "不匹配", f"选取组成项均有效、但{m[1]}在{m[2]}中不存在的一组值"
    elif m := re.fullmatch(r"(.{1,20})已配置且生效", condition):
        yield m[1], m[1] + "未配置", f"选一份缺少{m[1]}配置的隔离样本"
        yield m[1], m[1] + "失效", f"保留{m[1]}配置，调整到已失效的业务日"
    elif m := re.fullmatch(r"(.{1,20})未重复", condition):
        yield m[1], m[1].removesuffix("号码") + "重复", f"复用另一条演练记录已有的{m[1]}，先验证重复值确实存在"
    elif m := re.fullmatch(r"(.{1,20}下)无(.{1,25})", condition):
        yield m[2], "仍有" + m[2], f"在{m[1]}保留一条{m[2]}，先从关联明细确认存在"
    elif m := re.fullmatch(r"(.{1,20})存在", condition):
        yield m[1], m[1] + "不存在", f"使用不存在的{m[1]}，从独立清单确认该记录缺失"


def _validation_checks(raw: str) -> Iterator[Example]:
    if validation_span(raw) != len(raw) or "。" not in raw:
        return
    requirements, failure = raw.split("。", 1)
    intro, body = re.split("[：:]", requirements, maxsplit=1)
    subject = re.split("(?:必须|需要|需)(?:完成|校验|满足)", intro)[0]
    if not (effect := re.search(r"(阻断|拒绝)([\w ]{1,18}?)(?:[，,]?并|$)", failure)):
        return
    verb, action = effect.groups()
    reason = "核对阻塞明细与实际未满足项一致。" if "明细" in failure else "核对提示的具体原因与变更项一致。" if "原因" in failure else ""
    denied = f"应{verb}{action}。{reason}回查没有新生效的办理结果。"
    baseline = f"为{subject}准备一份所有条件均满足的隔离样本。每轮复制初态，只改一项，其余条件保持满足。"
    submit = f"提交{subject}，记录提示。按同一业务标识重开，核对办理状态与生效记录。"
    fields = re.split("[；;]", body)
    for field in fields:
        condition = field.strip()
        if m := re.fullmatch(r"([\w ]{1,25}日期)(不早于|不晚于)([\w ]{1,25}日期)", condition):
            left, op, right = m[1].strip(), m[2], m[3].strip()
            base = date(2026, 4, 15)
            for days, label in [(-1, "早于"), (0, "等于"), (1, "晚于")]:
                value = base + timedelta(days=days)
                ok = value >= base if op == "不早于" else value <= base
                yield Example(
                    f"{left}{label}{right}", "boundary", baseline, {left: value.isoformat(), right: base.isoformat()},
                    [f"固定{right}为 {base}，设置{left}为 {value}，即{label}对照日期。", submit],
                    condition, f"{left}满足{op}限制，不应因这项日期校验被拦截。" if ok else denied,
                )
            continue
        for key, label, change in _violations(condition):
            yield Example(
                f"{subject} · 仅{label}", "negative", baseline, {"变更项": key, "输入": label},
                [f"{change}，保留对照值和实际输入。", submit], condition, denied,
            )
    yield Example(
        f"{subject} · 修正后重提", "recovery", baseline, {"复查": "恢复合规样本", "条件数": len(fields)},
        [f"先使一项校验失败，保留失败记录。改回已核验的原值，确认 {len(fields)} 项均已满足。", submit],
        raw, f"不应再因原有失败项被{verb}。核对修正后的记录标识和生效次数，其他限制另记。",
        "修正后重提如何关联原记录？多项同时失败时，提示哪些原因？",
    )


def validation_examples(raw: str) -> Iterator[Example]:
    yield from _node_checks(raw)
    yield from _validation_checks(raw)
