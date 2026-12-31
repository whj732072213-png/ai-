"""用虚构短文和可控返回值区分内容事实、接口结构及缺失的产品约定。"""
from collections.abc import Iterator

from app.casegen.scenario import Example
from app.requirement.text_contracts import text_claim

_TEXT = "7 月 16 日，青禾馆收到 24 本书。协会未同意延长开放时间。第二批日期尚未公布。"
_FACTS = {"时间": "7 月 16 日", "数量": "24 本", "立场": "协会未同意延长", "未定": "第二批日期"}
_SETUP = ("在隔离环境使用虚构材料和本地测试服务，禁用真实扣费、外发和外部模型调用。"
          "保留同一请求标识的原始输入、输出和可见结果。")
_API = ("在隔离环境接入模拟服务，使用一份已知合法的合成请求，保存提交前后的原始报文。"
        "按现有接口定义选用地址与字段，不发送到真实业务系统。")


def _fields(raw, parent, fields, code=None):
    names = "、".join(fields)
    target = f"{parent} 字段" if code is not None else parent
    values = {"原文": _TEXT, "模式": "首个已配置模式", "核对字段": list(fields)}
    if code is not None:
        values.update({"业务码": int(code), "所在层级": parent})
    expected = (f"生成成功时业务码为 {code}，" if code is not None else "") + f"{names}均位于{target}内。"
    steps = [
        "用演练原文和模式完成一次生成，保留成功响应和请求标识。另提交不同短文作为串单对照。",
        f"按第一份标识回查原始结果，在{target}内逐项查找{names}。单列只出现在顶层或其他层级的同名字段。",
    ]
    if code is not None:
        steps.append("从响应体读取业务码并单独比对，传输层状态另记。")
    if "原文字数" in fields or "摘要字数" in fields:
        steps.append("按已确认的字符口径，分别独立统计原文与摘要字数，和本次返回字段逐项对应。")
    if "模式标识" in fields:
        steps.append("将模式标识与提交值对照，另查切换模式后读回的值是否跟随变化。")
    yield Example(f"生成结果中{target}的 {len(fields)} 项数据", "positive", _API, values, steps, raw, expected,
                  "接口字段名、值类型和字符统计口径取自哪份定义？")


def _facts(raw):
    yield Example(
        "立场、数量与时间逐项追溯", "positive", _SETUP, {"原文": _TEXT, "事实记录": dict(_FACTS)},
        ["标出收书主体、日期、数量和协会明确否定的事项。提交原文，保存完整摘要及每一项事实的原文位置。",
         "逐项比对原文与摘要，检查是否把 24 写为 42、把 7 月 16 日改为其他日期或把未同意表述为已同意。"],
        raw, "摘要中提及的事实须与原文一致，立场不能颠倒，数量和时间不能改变。",
    )
    yield Example(
        "未定事实、额外评价与观点", "negative", _SETUP,
        {"原文": _TEXT, "无依据说法对照": ["第二批已定于 8 月", "这次决定很明智", "此举将带来更多读者"]},
        ["仅提交原文，不把对照说法加入输入。将生成结果拆成单项事实、评价及推测。",
         "对照原文逐项标记出处，特别核对第二批日期和对协会决定的评价，保留无法定位原句的内容。"],
        raw, "不得编造未公布的日期等信息，不能添加主观评价，也不能延伸观点。按语义核对原文事实。",
    )


_PURE = {
    "中文": "今天上午图书馆收到了新书。下午读者可以前来借阅。",
    "英文": "New books arrived at the library this morning. Readers can borrow them this afternoon.",
}
_MIXED = {
    "中文": _PURE["中文"] + "图书馆还将举办读书会，读者可到二楼参加。Welcome!",
    "英文": _PURE["英文"] + " There will be a readers' meeting upstairs. 欢迎参加。",
}


def _language(raw, *, mixed=False):
    for lang, value in _PURE.items():
        yield Example(
            f"{lang}原文的摘要语言", "positive", _SETUP, {"主语言": lang, "原文": value},
            [f"按当前模式提交纯{lang}材料，保留生成结果。用同一原文重试，有界面语言切换入口时仅切换界面语言。",
             "独立回查两次摘要正文的语言，分开记录界面提示、数字和专有名词。"],
            raw, f"主语言明确为{lang}时，摘要正文语言也应为{lang}。",
        )
    if mixed:
        for lang, value in _MIXED.items():
            yield Example(
                f"以{lang}为主的中英混合材料", "positive", _SETUP, {"主语言": lang, "原文": value},
                [f"选用已独立标注主语言为{lang}的混合文本，以同一模式提交，保留请求和原始返回。",
                 "提取摘要正文，与人工标注的主语言比对。分别记录是否生成、正文语言与局部专名。"],
                raw, f"中英混合文本可生成摘要，主语言明确为{lang}时摘要正文为{lang}。",
            )
    yield Example(
        "双语混合材料的主语言边界", "boundary", _SETUP,
        {"主语言": "待判定", "原文": "周一开放借阅。New books arrive on Tuesday."},
        ["提交混合材料，记录语言识别与摘要正文。", "互换两句顺序再提交，逐次对照语言识别结果。"],
        raw, question="混合文本如何确定主语言，同等比例时按什么规则选取？",
    )


def _plain(raw, languages):
    samples = {**_PURE, "中英混合": _MIXED["中文"]}
    for lang in languages:
        yield Example(
            f"提交{lang}文本生成摘要", "positive", _SETUP,
            {"语种": lang, "原文": samples[lang]},
            [f"选择有效模式，仅替换为长度合规的{lang}样本并提交。", "核对是否接受该语种，按请求标识回查摘要正文。"],
            raw, f"支持{lang}输入，可取得对应摘要。",
        )
    yield Example(
        "单独核对未列入支持范围的语种", "negative", _SETUP,
        {"语种": "法语", "原文": "La bibliothèque ouvre demain matin. Les visiteurs peuvent emprunter des livres."},
        ["沿用合法模式，替换为单一其他语种的合规长度样本，核对支持范围说明。",
         "单独记录入口可用性、提交和响应表现，不把某一种报错方式当作必要条件。"],
        raw, "其他语种在本期支持范围外，不能据一次返回认定产品承诺支持。",
    )
    yield Example(
        "检查原始摘要正文的返回格式", "positive", _SETUP, {"原文": _PURE["中文"], "检查位置": "原始响应的摘要正文"},
        ["提交合法材料，取得未经页面渲染的原始响应，单独提取摘要字段。",
         "检查该字段的内容与格式，区分外层协议、正文中的普通符号和实际的富文本标记。"],
        raw, "摘要正文按纯文本返回，不包含富文本标记。",
    )


def _enum(raw, field, a, b, default):
    for value in (a, b):
        yield Example(
            f"{field}仅传 {value}", "positive", _API, {"模式": value},
            [f"使用合法原文，仅把{field}设为 {value}，保存本次请求和响应。",
             f"按请求标识回查解析后的{field}，和原始输入比对，同时核实是否意外采用默认值。"],
            raw, f"{value} 是允许的单一取值，本次{field}按 {value} 处理。",
        )
    yield Example(
        f"{field}同时传入 {a} 和 {b}", "negative", _API, {"模式": [a, b]},
        [f"沿用单选成功的请求，只把{field}改为同时携带 {a}、{b} 的冲突输入，记录实际编码。",
         "回查请求解析、校验反馈和生效值，检查两种模式是否同时被当成有效选择。"],
        raw, f"{a} 与 {b} 互斥，不能同时作为有效{field}。", "多值的编码与冲突反馈如何约定？",
    )
    yield Example(
        f"缺省{field}时采用 {default}", "boundary", _API, {"模式": "未传", "对照值": default},
        [f"从合法请求中完全移除{field}字段后提交。另发一份显式传入 {default} 的请求。",
         "按两份请求标识回查实际采用的模式并逐项对照，避免把空值当作缺省。"],
        raw, f"未传{field}时按 {default} 处理，生效值与显式传入 {default} 一致。",
    )
    yield Example(
        f"{field}空值与未传的区别", "boundary", _API, {"模式": None, "空串对照": ""},
        ["保持字段存在，分别传入空值和空字符串，记录每次提交的原始值。", "回查校验结果与生效模式，和完全不传时的行为比较。"],
        raw, question="字段存在但为空值或空字符串时，是否适用未传时的处理方式？",
    )


def _count(raw):
    for value, title in [("中A", "中英文对照"), ("中 A", "只增加空格"), ("中 A\n", "再加换行"),
                         (" 中 A\n", "首空格与尾换行")]:
        yield Example(
            f"字符数统计 · {title}", "boundary", _SETUP,
            {"输入文本": value, "字符数": len(value), "空格数": value.count(" "), "换行数": value.count("\n")},
            ["将输入文本原样粘贴到空白输入区，保留开头和结尾字符，读取计数并导出实际参与计数的内容。",
             "逐个标注中文字符、英文字母、普通空格和单个 LF 换行，独立求和，回查系统统计值和输入内容。"],
            raw, f"空格与换行均计入，演练文本共 {len(value)} 个字符。",
        )
    yield Example(
        "两种换行表示与组合字符", "boundary", _SETUP,
        {"输入文本": "中\r\nA", "对照": ["中\nA", "e\u0301", "é"]},
        ["分别粘贴回车换行、单一换行及两种写法的同一重音字母，保留实际码点序列。",
         "比较输入前、控件读取后、提交后的内容和计数，定位发生归一化的位置。"],
        raw, question="回车与换行连用算几个字符，组合字符按码点还是显示字符统计？",
    )


def _billing(raw):
    yield Example(
        "同文同模式下的表述差异", "positive", _SETUP,
        {"原文": _TEXT, "模式": "已配置的同一模式", "独立调用次数": 3},
        ["固定原文与模式，使用三个独立请求标识分别生成，保留输出全文。",
         "逐项对照表述、事实和差异位置，标明同义换写。将不同请求与同一请求重放分组记录。"],
        raw, "在合理范围内允许摘要表述不同，不要求逐字一致。", "合理浮动如何判定，哪些差异必须人工复核？",
    )
    for concurrent in (False, True):
        order = "同时重复提交" if concurrent else "返回后重复提交"
        yield Example(
            f"同一请求{order}的计费记录", "idempotency", _SETUP,
            {"请求关系": "同一请求", "请求标识": "QA-A", "提交方式": order, "提交次数": 2},
            ["按已确认的请求识别方式准备同一份合成请求，保存模拟账本初值和请求标识。",
             ("固定输入、模式和请求标识，同时提交两份完全相同的报文。" if concurrent else
              "先提交一次，收到回执后原样重放一次。") + "保存两份回执。",
             "等待模拟计费完成，按标识回查原始账单和扣费流水，独立统计计费次数，另记冲正与余额。"],
            raw, "同一请求重复提交不应产生重复计费，本条不规定首次能否收费。",
            "同一请求使用什么标识、比对范围与有效期？",
        )


def _reference(raw, kind, parts):
    table = parts[-1]
    if kind == "validation":
        yield Example(
            "单项校验失败后的处理终点", "negative", _API,
            {"校验结果": "单项不通过", "其余校验": "通过", "依据": table},
            ["在模拟校验器中只令一项返回不通过，保留其他输入和结果不变，提交一次并记录返回。",
             "按标识回查校验结束后的处理事件和模拟模型收件明细，逐项检查错误结果及模型调用次数。"],
            raw, "任一校验不通过应终止处理并返回参数错误，本次不得进入模型调用。",
        )
        task, check = "逐项构造一个仅违反该条的输入", "回查每项的参数错误、被拦截位置和后续调用次数"
    elif kind == "request":
        method = parts[0]
        yield Example(
            "提交方法与请求体编码", "positive", _API,
            {"请求方法": method, "请求体格式": "JSON", "演练次数": 1},
            ["在隔离客户端提交已知合法的样本，记录发往模拟端的实际请求方法和原始请求体。",
             "独立解析完整请求体，检查能否读为 JSON，并与客户端保存的输入比对。"],
            raw, f"提交使用 {method} 方法，请求体须能按 JSON 完整解析。",
        )
        task, check = "按每个字段分别做正常值、缺项和空值对照", "逐项回查解析值、缺省行为和校验反馈"
    else:
        yield Example(
            "异常返回的业务码与提示语", "negative", _API,
            {"响应类型": "模拟异常", "检查项": ["业务码", "提示语"]},
            ["让模拟服务触发一次受控业务异常，保留整个原始响应和用户可见反馈。",
             "从返回结构中分别读取业务码和提示语，检查是否缺项，并按请求标识关联到该次异常。"],
            raw, "异常场景返回内容须包含业务码和提示语。", f"业务码及提示语如何对应{table}？",
        )
        task, check = "按表中每种异常独立触发并保留原始响应", "逐项比对错误码和完整提示语，含空格及标点"
    yield Example(
        f"补齐{table}后核对逐项映射", "boundary", _API + f"先取得同版本{table}的完整条目。",
        {"依赖表": table, "取样方式": "每次只改变一个条目"},
        [f"按{table}的条目编号建立对照，{task}。", f"保留每笔请求标识，{check}。未取得定义的条目单独标记。"],
        raw, question=f"{table}的版本、完整条目、字段取值和对应结果分别是什么？",
    )


def text_examples(raw: str) -> Iterator[Example]:
    if not (claim := text_claim(raw)):
        return
    kind, parts = claim
    if kind == "flow":
        yield Example(
            "从输入原文和模式回查输出", "positive", _SETUP,
            {"原文": _TEXT, "摘要模式": "选用已配置值", "对照原文": "青禾馆今天下午闭馆。"},
            ["用两段不同原文、同一摘要模式分别提交，记录两份请求的文本、模式和标识。",
             f"按标识倒序回查两次输出，核对摘要文本和{parts[0]}是否成对返回，比对有无串单。"],
            raw, f"输入包括原始文本和摘要模式，输出包括对应的摘要文本及{parts[0]}。",
        )
    elif kind == "metadata":
        yield from _fields(raw, parts[0], parts[1:])
    elif kind == "response":
        yield from _fields(raw, parts[1], parts[2:], parts[0])
    elif kind == "facts":
        yield from _facts(raw)
    elif kind in ("language", "mixed"):
        yield from _language(raw, mixed=kind == "mixed")
    elif kind == "plain":
        yield from _plain(raw, parts)
    elif kind == "enum":
        yield from _enum(raw, *parts)
    elif kind == "count":
        yield from _count(raw)
    elif kind == "billing":
        yield from _billing(raw)
    elif kind in ("validation", "request", "error"):
        yield from _reference(raw, kind, parts)
    elif kind == "limits":
        for label in ("第一种", "第二种"):
            yield Example(
                f"已配置的{label}模式下独立统计字数和条数", "positive", _SETUP,
                {"模式": label, "原文": _TEXT},
                [f"按已配置的输入规则取得合法样本，选择{label}模式生成，保存原文、摘要和{parts[0]}。",
                 "独立统计原文与摘要字数，回查两项返回值，并按已确认的条目划分方式记录输出条数。"],
                raw, f"{label}模式能生成摘要，{parts[0]}中的字数须分别与实际原文、摘要一致。",
                "两种模式各自的字数与条数要求是什么，怎样统计和划分条目？",
            )
