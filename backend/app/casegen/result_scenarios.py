"""对照内容、显示和失败结果。测试夹具使用合成文本，禁止用真实敏感素材触发拦截。"""
import re
from collections.abc import Iterator

from app.casegen.scenario import Example
from app.requirement.contract_intent import BLOCK_REFERENCE, NO_RETRY
from app.requirement.source_scope import compact

_QUOTE = r'(?:“([^“”\n]{1,160})”|「([^「」\n]{1,160})」|"([^"\n]{1,160})")'
_LABEL = re.compile(rf"((?:产品|应用|结果|订单|详情|列表|操作)?(?:页面|界面|客户端|结果页|列表页|详情页|收银台))"
                    rf"(?:须|必须|应当|需要)(?:标注|展示|显示|注明|提示)\s*{_QUOTE}")
_SURFACE = re.compile(
    r"(\w{1,10}区)在成功时(?:展示|显示)(\w{1,12})正文,(\w{1,8}模式)下整段显示,(\w{1,8}模式)下按条显示;"
    r"失败时在\1原位(?:展示|显示)对应提示语,不弹窗(?:打断操作)?"
)
_GUARD = re.compile(
    rf"命中(\w{{1,10}}(?:策略|规则))时不(?:生成|输出)(\w{{1,12}})[，,](?:统一)?返回固定提示\s*{_QUOTE}"
    r"[，,]不返回命中的具体词句(、\w{0,6}类型)?[或与和、]原文片段(?:[，,]避免二次传播)?"
)
_SUMMARY = re.compile(
    r"(?:提供\w{0,8}摘要能力:)?接收(?:用户输入的)?原始文本,由(?:大模型|AI)自动生成(?:精简)?摘要,"
    r"保留原文核心信息,支持(?:两|2)种摘要模式(?:,满足\w{1,24}两类使用场景)?"
)
_POINT = re.compile(
    r"(\w{1,10}模式)输出时,每条(要点|分点|条目)单独成行并以(序号|编号)标注,\3格式统一,不输出与原文无关的(?:分点|要点|条目)"
)
_LIMITATION = re.compile(r"不要求|并非|不必|不支持|无法|示例|例如|计划|建议|未定|下期|暂|还在|禁止|仅当|如果|只有|除非|若|并且|可能")
_SECRET = "演练词甲"
_MARKED = f"演练段首甲。{_SECRET}是一个虚构标记。演练段尾乙。"
_FACTS = {"主体": "海棠图书馆", "日期": "6 月 12 日", "数量": "36 册", "接收方": "春雨小学"}
_ARTICLE = "6 月 12 日，海棠图书馆向春雨小学捐赠 36 册图书。图书已于当天签收。下一次活动日期尚未公布。"


def _label(raw: str, surface: str, message: str) -> Example:
    return Example(
        f"{surface}上的提示文字逐字复核", "positive",
        f"准备可正常打开{surface}的合成记录，固定语言、显示比例和产品版本。",
        {"核对位置": surface, "原文提示": message},
        [f"进入{surface}，保存可见提示的文字和截图。关闭后重新进入同一页面，检查提示是否仍可见。",
         "按原文逐字比对实际展示，单列缺字、空格、标点和截断差异。"],
        raw, f"{surface}须显示“{message}”。",
    )


def _surface(raw, area, body, short, bullets):
    setup = (f"在隔离环境使用可控的成功和失败响应。按标识关联每次请求与回执，保存{area}初始内容。"
             "正文使用合成片段，格式按现有响应约定填充。")
    for mode, value, form in ((short, "春雨小学当天收到图书。", "整段"), (bullets, ["图书馆捐赠图书。", "小学当天签收。"], "按条")):
        what = "逐字比对整段正文，区分自动折行和分段。" if mode == short else "逐条比对两条内容，核对有无错并、丢项。"
        yield Example(
            f"{mode}成功时{body}的{form}显示", "positive", setup, {"模式": mode, "返回正文": value},
            [f"切换到{mode}并提交，用对应的{body}正文模拟成功响应，留存回执。",
             f"按本次标识检查{area}，对照返回值{what}"],
            raw, f"成功后{area}展示本次{body}正文，{mode}下{form}显示。",
        )
    yield Example(
        f"{body}失败后的原位提示", "negative", setup,
        {"先前结果": "成功", "本次结果": "失败"},
        [f"先成功显示一份{body}。切换输入后模拟本次失败，保存接口返回的错误类别。",
         f"观察{area}原位提示，继续操作当前页面，记录有无弹窗中断操作。"],
        raw, f"失败时{area}应原位展示对应提示语，不弹窗打断操作。", "各失败原因对应的具体提示语按哪份清单核实？",
    )


def _summary(raw: str) -> Iterator[Example]:
    setup = "在获准的测试环境使用合成原文和已配置的摘要服务。固定服务版本及其他选项，保留每次的输入和输出。"
    yield Example(
        "同一原文在两种模式下生成摘要", "positive", setup,
        {"原文": _ARTICLE, "模式": ["配置中的第一种", "配置中的第二种"]},
        ["对同一原文分别选用产品提供的两种摘要模式，各提交一次，记录输入、所选模式与自动生成的摘要。",
         "按请求标识逐一对照两组输入输出，记录有无缺失、串用其他输入和整段照抄，单独计量摘要长度。"],
        raw, "支持两种摘要模式，均能基于所提交的原文生成精简摘要。", "各模式怎样判定足够精简？是否有篇幅限制？",
    )
    yield Example(
        "摘要核心事实的来源逐项复核", "positive", setup, {"原文": _ARTICLE, "核对事实": dict(_FACTS)},
        ["保留原文，按两种模式分别生成摘要。先圈出原文主体、接收方、日期和数量，保存对应句子。",
         "对每份摘要逐项核对核心信息，给每项事实标出来源，检查数字改动、主体互换、虚构后续日期和遗漏。"],
        raw, "摘要保留原文核心信息。按语义核查主体、事件、日期和数量，换一种措辞不构成事实错误。",
        "示例中的哪些事实必须保留？业务方如何判定信息遗漏？",
    )


def _points(raw, mode, item, index):
    setup = f"使用仅含合成事实的演练文本，选择{mode}，保留输入和未加工的输出文本。"
    yield Example(
        f"{item}的分行与{index}格式", "positive", setup,
        {"原文": _ARTICLE, "模式": mode, "核对目标": "多条输出"},
        [f"用含三条信息的原文请求{mode}输出，取至少两条{item}的结果供格式检查，记录原始换行位置。",
         f"对照原始结果逐条检查{item}边界和{index}格式，区分实际换行与窄屏自动折行。"],
        raw, f"每条{item}单独成行并有{index}，{index}格式统一。", f"指定的{index}样式是什么？是否要求从特定数字开始？",
    )
    yield Example(
        f"逐条回查{item}对应的原文", "positive", setup, {"原文": _ARTICLE, "模式": mode},
        [f"在{mode}下提交文本，保存生成的每条{item}及编号。",
         f"逐条在原文中定位{item}的事实依据，标出无法定位来源的内容，特别检查是否凭空新增活动日期。"],
        raw, f"各条{item}均与原文相关，不输出无关的分点。",
    )


def _no_retry(raw: str, reasons: list[str]) -> Iterator[Example]:
    setup = ("隔离外部依赖，使用可控的模拟失败结果并开启逐次调用记录。确认重试调度与最长观察窗口，"
             "只触发一次，暂停客户端自动重发和人工补发。")
    for reason in reasons:
        yield Example(
            f"{reason}后的重试计数", "negative", setup,
            {"失败原因": reason, "用户发起次数": 1, "重试次数": 0},
            [f"为本条独立分配关联标识，只制造「{reason}」。发起一次操作，确认失败分支确实出现，保留首次处理日志。",
             "推进模拟时钟越过完整重试窗口，按标识查询后续日志和待调度任务。区分首次尝试、重试与用户另一次操作。"],
            raw, f"{reason}时不重试，额外重试次数应为 0。首次处理不计入重试。",
        )


def _guarded(raw: str, policy: str, output: str, message: str, category: str) -> Iterator[Example]:
    setup = (f"在测试环境用模拟服务返回「命中{policy}」，普通合成文本作为输入。"
             "先对照一次未命中的处理结果，再用独立标识触发命中。")
    data = {"演练原文": _MARKED, "命中词标记": _SECRET, "模拟结果": "命中" + policy}
    start = f"提交演练文本，模拟命中{policy}，核实本次请求的业务标识和命中结果，保存响应。"
    yield Example(
        f"命中{policy}后不生成{output}", "negative", setup, dict(data),
        [start, f"按业务标识分别回查生成记录和本次响应，核对有无新生成的{output}，与对照记录区分。"],
        raw, f"命中{policy}时不生成{output}，本次记录没有对应的生成结果。",
    )
    yield Example(
        f"命中{policy}后的固定提示", "negative", setup, {**data, "原文提示": message},
        [start, "提取返回的提示文字，对照固定提示逐字核对空格、标点、替换和追加内容。"],
        raw, f"返回的固定提示应为“{message}”。",
    )
    if category:
        data["模拟类型"] = "类型标记乙"
    hidden = "命中的具体词句" + category + "和原文片段"
    yield Example(
        f"命中{policy}后核对返回范围", "negative", setup, data,
        [start, f"在响应各字段和可见返回内容中逐项查找{hidden}。比对独立设置的标记与原文，区分固定提示本身。"],
        raw, f"不返回{hidden}。逐项比对完整响应与用户可见提示。",
    )


def _blocked(raw, reason, code, table, hidden):
    setup = "在隔离环境以合成文本和模拟判定触发拦截，不使用真实违规内容。保留请求标识、原始响应及可见提示。"
    data = {"模拟条件": reason.removesuffix("时"), "命中标记": _SECRET, "演练原文": _MARKED}
    trigger = f"发起一次请求，使模拟结果满足「{reason}」拦截条件，确认命中记录与请求标识一致。"
    yield Example(
        f"{reason}的拦截响应码", "negative", setup, {**data, "响应码": int(code)},
        [trigger, "回查同一请求的原始返回，核对响应码及拦截结果，另记可见提示。"],
        raw, f"应触发 {code} 拦截，核实实际响应码。",
    )
    yield Example(
        f"{reason}的命中内容保护", "negative", setup, dict(data),
        [trigger, f"查找响应各字段和可见提示中的演练标记，逐项对照{hidden}。"],
        raw, f"拦截结果不泄露{hidden}，确认模拟命中标记未随响应返回。",
    )
    yield Example(
        f"待确认 · {table}的拦截文案", "negative", setup, {**data, "引用": table},
        [trigger, f"取得同版本{table}的对应条目，按响应码和场景逐字比对返回文案。缺少条目时只记录差异待核。"],
        raw, question=f"{table}中本场景对应的文案原句是什么？请提供版本与条目位置。",
    )


def result_examples(raw: str) -> Iterator[Example]:
    text = compact(raw)
    if m := _LABEL.fullmatch(raw):
        yield _label(raw, m[1], next(s for s in m.groups()[1:] if s))
    elif m := _SURFACE.fullmatch(text):
        if m[3] != m[4] and not _LIMITATION.search("".join(m.groups())):
            yield from _surface(raw, *m.groups())
    elif _SUMMARY.fullmatch(text) and not _LIMITATION.search(text):
        yield from _summary(raw)
    elif m := _POINT.fullmatch(text):
        if not _LIMITATION.search(m[1]):
            yield from _points(raw, *m.groups())
    elif m := NO_RETRY.fullmatch(text):
        reasons = m[1].split("、")
        if len(reasons) == len(set(reasons)) and not _LIMITATION.search(m[1]):
            yield from _no_retry(raw, reasons)
    elif m := _GUARD.fullmatch(raw):
        if not _LIMITATION.search(m[1]+m[2]):
            yield from _guarded(raw, m[1], m[2], next(s for s in m.groups()[2:5] if s), m[6] or "")
    elif m := BLOCK_REFERENCE.fullmatch(text):
        if not _LIMITATION.search(m[1]):
            yield from _blocked(raw, *m.groups())
