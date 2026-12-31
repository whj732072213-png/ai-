"""原文中的每项各自有观测办法。未知的可接受范围不能由一组样本反推。"""
from collections.abc import Iterator

from app.casegen.scenario import Example
from app.requirement.enumerated_contracts import list_rule


def _values(raw, subject, names):
    yield Example(
        f"{subject} · 核对完整取值集合", "positive",
        "在隔离环境准备可以核对全部可用选项的账号与数据，先排除分页、筛选和权限限制。",
        {"字段": subject, "原文取值": list(names), "声明数量": len(names)},
        [f"从产品提供的配置或查询入口读取{subject}的所有有效取值，保留实际名称、标识和对应关系。",
         "逐一对照原文与实际集合，分别列出缺项、多项和重复标识，再核对数量，不能只比总数。"],
        raw, f"{subject}的取值集合与「{'、'.join(names)}」一致，共 {len(names)} 项。",
    )
    yield Example(
        f"{subject} · 核对列表外的取值", "negative",
        "隔离环境使用字段格式有效的演练数据。取一个明确未列入范围且不是现有取值别名的样本。",
        {"字段": subject, "合法对照": names[0], "对照变化": "仅改为列表外的值"},
        [f"先用「{names[0]}」核对{subject}。使用相同入口查看是否能选入范围外的样本，记录限制位置。",
         "如入口允许试填，重开同一条记录并回查生效值，核对该样本是否被当作合法取值。"],
        raw, f"列表外的样本不能作为{subject}的合法取值生效。",
    )


def _fields(raw, rule):
    subject, names = rule.subject, rule.members
    action = rule.blocked_action
    attempt = f"尝试{action or rule.event}并" if action or rule.event else ""
    for field in names:
        result = f"「{field}」留空时不满足填写要求，补入合法值后满足这一项。其他条件单独核对。"
        if action:
            tip = "并提示缺失字段" if rule.prompt_missing else ""
            result = f"「{field}」留空时禁止{action}{tip}。补入合法值后不再因该项缺失拦截，其他条件单独核对。"
        elif rule.kind == "optional":
            result = f"「{field}」可以留空，不能仅因未填写此项而被拦截。其他条件单独核对。"
        yield Example(
            f"{rule.context} · 仅留空{field}", "positive" if rule.kind == "optional" else "negative",
            "在隔离环境先保存一份内容完整的合成样本作为对照，每次从相同副本开始。",
            {"仅留空": field, "其他已填": [name for name in names if name != field]},
            [f"在{subject}中仅留空「{field}」，保持其他输入有效，{attempt}记录产品提示及实际收到的值，排除默认填充。",
             f"只补填「{field}」后按同一步骤复核，回查实际内容，比较两次该项的完整性判断。"],
            raw, result,
        )


def _members(raw, kind, subject, names):
    for index, name in enumerate(names, 1):
        marker = f"QA-{index:02d}"
        if kind == "source":
            title = f"从{name}回查{subject}的来源"
            start = f"只通过模拟的「{name}」产生一条带标记 {marker} 的{subject}，留存源端明细和时间。"
            check = f"在汇总端按标记回查同一条{subject}，对照来源明细并排除其他入口生成的记录。"
            result = f"能在{subject}中找到来自「{name}」的样本 {marker}，核对结果与来源记录一致。"
        elif kind == "assignment":
            title = f"{subject} · 以{name}方式指定"
            start = f"用「{name}」方式指定{subject}，先从独立人员清单核实样本 {marker} 对应的目标人员。"
            check = f"发起一次模拟流转，按标记回查实际{subject}，对照清单逐人比对，排除上一次的选择。"
            result = f"支持「{name}」方式，样本 {marker} 的实际{subject}与预先核实的目标人员相符。"
        else:
            label = "结果" if kind == "result" else "分类"
            title = f"{subject} · 核对{label}「{name}」"
            start = f"为样本 {marker} 准备经业务方确认对应「{name}」的条件，记录依据，通过正常入口完成{subject}处理。"
            check = f"按业务标记回查处理明细，将实际{label}与样本标签逐一核对，排除同名的另一条记录。"
            result = f"样本 {marker} 的{subject}{label}为「{name}」，与原文列出的一项对应。"
        yield Example(
            title, "positive", "使用隔离环境的合成样本，先确认每项的适用条件。关闭真实业务通知和外发。",
            {"核对项": name, "样本标记": marker}, [start, check], raw, result,
        )
    if kind == "categories" and "不同类型对应" in raw:
        missing = "补偿方式与计算倍数" if "计算倍数" in raw else "补偿计算与流程节点"
        yield Example(
            f"逐类补齐{subject}的处理依据", "boundary", "在隔离环境保留每类样本及其实际判定依据。",
            {"分别核对": list(names)},
            ["逐类记录触发条件和实际处理明细，单列缺失的依据。", "依据补齐后逐项对照，保留可复查的样本和结果。"],
            raw, question=f"{'、'.join(names)}分别适用哪些{missing}？请逐类提供依据和示例。",
        )


def list_examples(raw: str) -> Iterator[Example]:
    rule = list_rule(raw)
    if not rule:
        return
    kind, subject, members = rule.kind, rule.subject, rule.members
    if kind == "values":
        yield from _values(raw, subject, members)
    elif kind in ("required", "optional"):
        yield from _fields(raw, rule)
    elif kind in ("result", "source", "assignment", "categories"):
        yield from _members(raw, kind, subject, members)
    elif kind == "layout":
        order = " → ".join(members)
        yield Example(
            f"核对{subject}的 {len(members)} 个区域与顺序", "positive",
            f"在隔离环境用同一账号进入{subject}，准备能显示各区内容的记录。",
            {"页面": subject, "展示顺序": list(members)},
            [f"打开{subject}并等待内容稳定，从顶部滚动到底部，逐个记录实际出现的区域和位置。",
             f"对照原文逐项标出遗漏或顺序颠倒的相邻区域，保留能看到相对位置的截图。"],
            raw, f"列出的区域均可见，从上到下依次为{order}。",
        )
    elif kind == "degrade":
        for name in members:
            yield Example(
                f"仅{name}不可用时核对降级反馈", "recovery",
                "在隔离环境用模拟依赖执行同一有效请求，先记录全部依赖可用时的状态。每轮还原上轮设置。",
                {"唯一不可用": name, "其余可用": [d for d in members if d != name]},
                [f"仅将{name}设为不可用，确认其他依赖可用。重放请求，查看{subject}的实际降级状态。",
                 "保留请求标识和用户看到的完整提示，恢复依赖。汇总各次单项故障记录，逐一对照提示。"],
                raw, f"仅{name}不可用时{subject}进入降级状态，返回的失败提示与其余单项故障一致。",
            )
    elif kind == "boundary":
        yield Example(
            f"只传错{subject}值时核对错误类型", "negative",
            "在隔离环境准备一条有效请求和已核实的非法模式值。",
            {subject: "已确认的非法值", "其余参数": "与有效请求一致"},
            [f"先提交有效请求作为对照。仅替换{subject}，保持文本和其余参数不变。",
             "提交并读取原始返回，核对错误类别及对应字段，保留两次请求差异。"],
            raw, f"{subject}传入非法值时返回模式错误。",
        )
        yield Example(
            "逐项补齐边界输入的预期", "boundary",
            "在隔离环境固定一个合法模式，保留未经裁剪的输入。",
            {"分别输入": list(members), subject: "固定合法值"},
            ["依次构造所列文本。空格使用普通空格，指定长度时重复单个汉字，提交前独立计数。",
             "逐项提交，记录服务收到的实际长度、返回结果与错误提示，留给需求方逐项确认。"],
            raw, question=f"{'、'.join(members)}各自应接受还是拒绝？如何计数、处理空白并核对返回值？",
        )
