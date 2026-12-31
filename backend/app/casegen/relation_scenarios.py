"""按主体、作用域与版本建立成对对照。输入值是演练示例，限定词取自完整声明。"""
import re
from collections.abc import Iterator
from decimal import Decimal

from app.casegen.scenario import Example
from app.requirement import observable
from app.requirement.ambiguity import _cn_to_float

_DUAL = re.compile(r"(\w{1,12})(变更|调整|修改)(?:需|需要|必须)(?:双人|两人)(复核|审核|审批),\2前后\1快照(?:留存|保存|保留)")
_CHANGELOG = re.compile(r"(\w{1,20}?)([2-9两二三四五六七八九十])类(\w{1,10})均可完整走通,每类\3均生成不可删除的\3记录")
_VERSION = re.compile(
    r"(\w{1,12})采用时间切片存储:每(?:一)?次(?:变更|调整)生成一个版本,版本包含生效日期[与和、]失效日期"
)
_UNIQUE = re.compile(
    r"同一(\w{1,12})在同一时间点只允许存在一个有效版本,重叠时保存操作必须被拒绝"
)
_RATE = re.compile(
    r"各(\w{1,10})比例按城市配置,同一(\w{1,10})在当月发生跨城市(?:调动|变更)时,按(\w{1,15}地)对应的比例计算,不做分段计算"
)


def _dual(raw: str, field: str, verb: str, review: str) -> Iterator[Example]:
    setup = f"准备两位可独立{review}的演练人员和一笔待处理的{field}{verb}，另存变更前明细。每轮使用新的申请。"
    for second in ("甲", "乙"):
        same = second == "甲"
        relation = "同一人重复" if same else "两人分别"
        yield Example(
            f"{field}{verb} · {relation}{review}", "permission", setup,
            {"复核人": ["甲", second], "范围": "同一笔申请"},
            [f"甲针对本笔{field}{verb}完成第一次{review}。重开同一申请，由{second}尝试第二次{review}。",
             f"从处理明细按人员标识去重，核对{relation}{review}时的参与人数和最终状态。"],
            raw, (f"同一人重复操作不能满足双人{review}要求，回查变更是否提前生效。" if same else
                  f"两位不同人员各自{review}，应可区分两份记录。仅据此判定人数，其他审批条件另记。"),
        )
    yield Example(
        f"{field}{verb}的前后快照", "state_transition", setup,
        {"待改对象": "甲", "原值": "方案A", "改后": "方案B"},
        [f"记录变更前的{field}方案 A，提交调整为 B 的申请。按双人{review}流程完成一笔有效变更。",
         f"重查变更后的{field}明细，按同一申请和对象回查两份快照，对照变更时间及原值。"],
        raw, f"变更前的{field}快照为 A，变更后的快照为 B，两份都可按原对象回查。",
    )


def _pair(raw: str, a: str, x: str, b: str, y: str) -> Iterator[Example]:
    if a == b or x == y:
        return
    setup = f"准备同时具备{a}与{b}资格的独立样本，保存{x}和{y}的初态。涉及可选子项时只选已确认的范围。"
    for actions in ([a], [b], [a, b]):
        label = "仅发起" + actions[0] if len(actions) == 1 else f"同时发起{a}和{b}"
        yield Example(
            label + "的受理范围", "positive" if len(actions) == 1 else "state_transition",
            setup, {"发起动作": actions, "核对字段": [x, y]},
            [f"{label}，为所选动作填写有效变更值。记录提交标识、关联对象和受理范围。",
             f"重开申请，按{a}对应{x}、{b}对应{y}核对变更项。单独发起时检查另一项有无误带。"],
            raw, f"原文允许{label}，应能找到对应的受理内容。发起和最终生效分别记录。",
            "涉及哪些具体子项？同时发起的申请如何关联，部分失败时如何处理？" if len(actions) == 2 else "",
        )


def _log(raw: str, scope: str, numeral: str, event: str) -> Iterator[Example]:
    count = int(_cn_to_float(numeral))
    setup = f"先取得{scope}的{numeral}类{event}清单和各类办理前提。清单缺失时先标记阻塞，不能按自己拟定的类别验收。"
    yield Example(
        f"逐类核对{event}办理与留痕", "positive", setup, {"类别数": count, "每类样本": 1},
        [f"按确认清单逐一办理{numeral}类{event}，每类独立保留发起、完成凭证及业务标识。",
         "按类别与标识逐笔回查，列出未完成、无对应记录和重复关联项。"],
        raw, f"每类{event}均可走通，且均生成可回查的{event}记录。单列尚未取得样本的类别。",
        f"原文的{numeral}类{event}具体是哪些？类别清单以哪份资料为准？",
    )
    yield Example(
        f"核对{event}记录的删除限制", "negative", setup + "仅在可还原的隔离副本内演练。",
        {"类别数": count, "检查对象": event + "记录"},
        [f"逐类选取已完成的{event}记录，保存原值。在隔离副本查看删除入口并尝试删除，记录实际提示。",
         "刷新后从独立清单及历史明细按原标识回查，核对记录是否仍在。"],
        raw, f"每类{event}记录均不可删除，重查应能找到同一笔记录。",
    )


def _version(raw: str, entity: str) -> Iterator[Example]:
    setup = f"在隔离环境保存一个有初始版本的{entity}对象，准备两个不重叠的变更区间。"
    yield Example(
        f"{entity}连续变更的版本与起止日期", "state_transition", setup,
        {"对象": entity + "甲", "变更次数": 2},
        [f"依次对同一{entity}完成两次变更，分别记录操作标识、指定生效日期和失效日期。",
         "离开操作页，按原对象逐次对照历史版本号、变更记录和起止时间。"],
        raw, "每次变更独立生成一个版本，两个新版本均应含可核对的生效日期和失效日期。",
    )


def _versions(raw: str, entity: str, lookup: bool) -> Iterator[Example]:
    setup = f"将同一{entity}的甲乙两个版本设成可辨别的内容。以业务时区为准，另留不同对象作对照。"
    starts = ["2026-04-01", "2026-04-10"]
    ends = ["2026-04-15", "2026-04-25"]
    if lookup:
        versions = {"版本甲": starts, "版本乙": ends}
        for hit, day in (("甲", "2026-04-05"), ("乙", "2026-04-20")):
            yield Example(
                f"{entity}在 {day} 命中的有效版本", "positive",
                setup, {**versions, "查询日": day, "命中": hit},
                [f"记录甲乙两个版本的有效日期区间，按 {day} 查询同一对象的{entity}。",
                 "切换查询日期后再切回，按版本标识与保存的区间、内容逐项对照。"],
                raw, f"查询日在版本{hit}的区间内部，结果应为{hit}。核对对象、版本和内容是否一致。",
            )
        yield Example(
            f"{entity}生效与失效边界日", "boundary", setup, versions,
            ["依次以甲的生效日和失效日查询同一对象，再查两个版本之间的空档日。",
             "保留每个查询日、实际返回版本和提示，与区间内部的结果分开核对。"],
            raw, question="生效和失效日期的边界是否包含当天？空档日应当返回什么结果？",
        )
    else:
        for label, begin, outcome in [
            ("重叠", "2026-04-08", "同一对象的两个有效版本发生重叠，应拒绝保存并保留原版本。"),
            ("不相交", "2026-04-15", "两个版本不相交，不应因重叠校验被误拦，其他限制另记。"),
            ("相邻边界相同", "2026-04-10", ""),
        ]:
            yield Example(
                f"{entity}两个版本的有效区间{label}", "boundary", setup,
                {"版本甲": starts, "版本乙": [begin, ends[1]]},
                [f"保留甲的有效期 4 月 1 日至 10 日，将同一{entity}的版本乙设为从 {begin} 至 4 月 25 日并尝试保存。",
                 "重开两个版本，按日期比对有效记录数、原值和保存结果，另查其他对象同期的有效版本。"],
                raw, outcome, "" if outcome else "相邻两段共享一天时算重叠吗？生效、失效边界分别如何认定？",
            )


def _rate(raw: str, category: str, who: str, key: str) -> Iterator[Example]:
    rates = {"城市甲": "0.08", "城市乙": "0.06"}
    setup = (f"把同一{category}的两套比例置于隔离参数副本。仅为验证取值，示例基数 1000，城市甲 8%，城市乙 6%。"
             "先核实可独立按比例复算，其他调整项保持一致。")
    for city in rates:
        value = Decimal("1000") * Decimal(rates[city])
        yield Example(
            f"当月跨城 · {key}为{city}", "boundary", setup,
            {key: city, "演练基数": "1000", "配置": rates, "演练结果": str(value)},
            [f"让同一{who}在当月中旬从城市甲调动至城市乙，将{key}设为{city}，按相同基数试算。",
             f"切换试算月份再返回，核对{key}、比例参数来源及逐项计算明细，比较按在岗天数分段的差异。"],
            raw, f"按{key}对应的比例计算，不做分段计算。演练参数下应为 {value}，以已确认的实际基数与配置另行复算。",
        )


def relation_examples(raw: str) -> Iterator[Example]:
    text = observable.compact(raw)
    if rule := _DUAL.fullmatch(text):
        yield from _dual(raw, *rule.groups())
    elif rule := observable.PAIR.fullmatch(text):
        yield from _pair(raw, *rule.groups())
    elif rule := _CHANGELOG.fullmatch(text):
        yield from _log(raw, *rule.groups())
    elif rule := _VERSION.fullmatch(text):
        yield from _version(raw, rule[1])
    elif rule := observable.LOOKUP.fullmatch(text):
        yield from _versions(raw, rule[1], True)
    elif rule := _UNIQUE.fullmatch(text):
        yield from _versions(raw, rule[1], False)
    elif rule := _RATE.fullmatch(text):
        yield from _rate(raw, *rule.groups())
