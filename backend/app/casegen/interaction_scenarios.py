"""输入区对照、互斥状态和异步按钮。界面对照保留人工操作与独立请求记录。"""
from collections.abc import Iterator

from app.casegen.scenario import Example
from app.requirement.interaction_contracts import interaction

_SETUP = ("在隔离页面使用合成数据，关闭外部发送和真实业务写入。准备空白会话与模拟服务，"
          "保留操作前后的控件值、可见反馈和请求明细。")


def _length(raw, field, corner, comparison, amount, button):
    ceiling = int(amount)
    yield Example(
        f"{field}多行粘贴与计数位置", "positive", _SETUP,
        {"输入文本": "甲\n乙" if ceiling >= 3 else "甲", "计数位置": corner, "上限": ceiling},
        [f"打开空{field}，检查文本框是否支持多行。粘贴演练文本，保持焦点在文本框中，记录计数变化。",
         f"删除一个字符，观察{corner}的变化。回读输入框内容并与粘贴内容和界面显示的上限对照。"],
        raw, f"{field}支持多行和粘贴，{corner}实时显示已输入字符数与上限 {ceiling}。",
    )
    for size in [ceiling - 1, ceiling, ceiling + 1]:
        reached = size >= ceiling if comparison == "达到" else size > ceiling
        action = f"将“甲”重复 {size} 次，精确生成 {size} 字符，独立计数后粘贴到空白框。" if size else "先粘贴一个“甲”，再全部删除。"
        yield Example(
            f"{field}粘贴后计数 {size} 字符", "boundary", _SETUP,
            {"重复字符": "甲", "目标字符数": size, "上限": ceiling, "触发条件": comparison},
            [action, f"保持不失焦，回读实际字符数。检查{corner}的数字与颜色，再用鼠标和键盘尝试操作{button}按钮。",
             "按操作时间回查模拟端请求记录。若输入被截断，单列实际字符数及触发路径是否可达。"],
            raw, f"实际输入 {size} 字符时" + (f"计数文字变红并禁用{button}按钮，操作不得提交请求。"
                                            if reached else "未触发这条字数限制，其他校验独立核对。"),
        )
    yield Example(
        f"{field}删减回到限制以内", "recovery", _SETUP,
        {"起始字符数": ceiling+1, "删除字符数": 2, "最终字符数": ceiling-1},
        [f"粘贴 {ceiling+1} 个“甲”，保存实际输入数、计数颜色与按钮状态。",
         f"连续删除两个字符，回读{field}，比较每步显示值和{button}按钮状态，记录有无遗留请求。"],
        raw, question="回到限制以内时，计数颜色和按钮在何时恢复，还需要满足哪些条件？",
    )


def _text_cap(raw, field, amount, prompt, action):
    limit = int(amount)
    for n in (limit-1, limit, limit+1):
        check = f"共 {n} 个字符，没有超过上限，不能仅因超长而拦截。其他约束另行核对。"
        if n > limit:
            check = f"输入超过 {limit} 个字符，应" + ("提示并" if prompt else "") + f"禁止{action}。"
        yield Example(
            f"{field} · {n} 个字符后{action}", "boundary", _SETUP,
            {"输入文本": "甲"*n, "字符数": n, "上限": limit},
            [f"固定其他字段的有效值，清空「{field}」，输入演练文本。回读原值并逐字计数，记录有无截断。",
             f"尝试{action}并记录提示。回查同一记录的值和请求，区分输入限制与{action}限制。"],
            raw, check,
        )


def _choice(raw, a, b, default):
    yield Example(
        "首次进入时的默认模式", "positive", _SETUP,
        {"可选模式": [a, b], "状态": "从未做过选择"},
        ["使用无历史选择的新会话打开页面，记录全部选项、选中标记和控件类型。",
         "不进行切换先回读当前值，再分别操作两项，记录每次同时选中的项数。"],
        raw, f"单选控件包含{a}和{b}，默认选中{default}，两项不能同时选中。",
    )
    for first, other in ((a, b), (b, a)):
        yield Example(
            f"从{first}切换为{other}", "state_transition", _SETUP,
            {"切换前": first, "切换后": other, "输入文本": "演练甲 A\n演练乙"},
            [f"先选{first}，在输入框粘贴两行文本，保存切换前的完整值和选中项。",
             f"仅切换到{other}，回读选中项和输入框内容，逐段对照文字、空格和换行，另记格式变化。"],
            raw, f"切换后只选中{other}，已输入的文本不应被清空。",
        )


def _loading(raw, control, action, message):
    button = control + "按钮"
    yield Example(
        button + "加载状态和原样提示", "state_transition", _SETUP,
        {"按钮": button, "请求状态": "模拟服务暂不返回", "加载文案": message},
        [f"准备合法输入，单击{button}并在模拟端暂停响应，记录点击前后状态。",
         "在请求仍未完成时回读按钮状态与可见文案，逐字对照空格、标点和截断情况。"],
        raw, f"点击后进入加载态，{button}置灰，加载文案为“{message}”。",
    )
    yield Example(
        button + "加载期间防重复", "idempotency", _SETUP,
        {"操作": "连点两次并按一次回车", "首个请求": "保持加载"},
        [f"保持模拟响应挂起，快速连点{button}两次，再在控件聚焦时按回车。记录每次操作时刻。",
         "只统计首个请求完成前的提交，区分重复点击与内部重试，独立回查模拟端接收记录和业务标识。"],
        raw, f"{button}在加载期间置灰，不允许重复提交。连点和回车不能产生额外的用户提交。",
    )
    for end in ("成功", "报错"):
        yield Example(
            f"{action}{end}后{button}恢复", "recovery", _SETUP,
            {"首次响应": end, "后续操作": "再次单击"},
            [f"单击{button}，确认加载态后让模拟端返回{end}，记录完成事件和按钮状态。",
             f"在输入仍合法时再次单击{button}，从模拟端独立回查新的交互是否到达，区分两次操作。"],
            raw, f"{action}{end}后{button}恢复可点击状态。再次操作的业务结果另查。",
        )


def _pagination(raw, subject, amount, *keys):
    limit = int(amount)
    scope = "、".join(keys)
    filters = f"按已确认的{scope}组合条件查询，保留实际条件和对照清单。" if keys else f"打开{subject}，记录当前条件。"
    for count in sorted({0, limit-1, limit, limit+1}):
        data = {"单页上限": limit, "命中条数": count}
        if keys:
            data["组合查询字段"] = list(keys)
        if count:
            pages = (count+limit-1)//limit
            data["最少非空页数"] = pages
            result = (f"共 {count} 条，至少 {pages} 个非空页，每页不超过 {limit} 条。"
                      "与样本清单逐一核对，编号全部匹配，无重复、无遗漏。")
        else:
            result = "没有命中记录，不残留上次结果，不混入其他编号。"
        yield Example(
            f"{subject}翻页核对 · 命中 {count} 条", "boundary",
            "在隔离环境固定可见范围、排序和数据快照。准备有唯一编号的合成记录，按业务口径预先标明命中与不命中，"
            "确认过滤规则后再查，不能从待测列表反推预期。",
            data,
            [f"先查一组有结果的样本，再切换至独立核定命中 {count} 条的样本。"+filters,
             "保持条件不变，逐页记录条数和全部编号，直至遍历完毕。保留重复项，与独立清单逐条比对。"
             "出现翻页循环时停止并保留当页证据。"],
            raw, result,
        )


def interaction_examples(raw: str) -> Iterator[Example]:
    if not (rule := interaction(raw)):
        return
    factory = {"length": _length, "text_cap": _text_cap, "choice": _choice, "loading": _loading, "pagination": _pagination}[rule.kind]
    yield from factory(raw, *rule.parts)
