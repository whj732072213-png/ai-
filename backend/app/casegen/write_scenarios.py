"""同一记录和同一批次的可执行对照。判定以回读为准，不让界面反馈替代实际写入。"""
from collections.abc import Iterator

from app.casegen.scenario import Example
from app.requirement.write_policies import RecordEdit, ReviewedEdit, RowImport, write_policy


def _edits(raw: str, rule: RecordEdit):
    record, event, field = rule.record, rule.event, rule.field
    submit, actor = rule.submit, rule.actor
    values = ("样本甲", "样本乙")
    if field.endswith(("人数", "件数", "数量")):
        values = (2, 3)
    elif field.endswith("时间"):
        values = ("10:00", "11:00")
    setup = (f"在隔离环境选有修改权限的同一人，准备两笔可操作的{record}，记录编号和{field}原值，"
             f"一笔作对照。按真实字段格式现场合成两种合法值，只留演练代号。每项用新样本。")
    base = {"对象": record, "字段": field, "原值": values[0], "新值": values[1]}
    read = (f"退出编辑，另开窗口按编号回查{record}的{field}、状态和变更明细，"
            f"再查未操作的对照编号，排除缓存和串改。")
    yield Example(
        f"{record}{event}前保存新{field}", "positive", setup,
        {**base, "开始阶段": event + "前", "能否修改": True},
        [f"确认当前{record}尚未{event}，把{field}从原值改为新值并保存，记下回执时间。", read],
        raw, f"{event}前允许修改，目标{record}应能读回{field}新值，对照保持原值。",
    )
    if rule.after_allowed:
        yield Example(
            f"{record}{event}后继续修改{field}", "positive", setup,
            {**base, "开始阶段": event + "后", "能否修改": True},
            [f"完成{event}后重新打开同一编号，记录此时的{field}原值，填入合法新值并保存。", read],
            raw, f"{event}后仍允许修改{field}，回查应读到新值，已{event}状态保持，对照仍为原值。",
        )
        return
    yield Example(
        f"{record}{event}后重新进入修改{field}", "negative", setup,
        {**base, "开始阶段": event + "后", "能否修改": False},
        [f"使目标{record}完成{event}，核对变更时刻和此时的原值。重新进入详情尝试修改{field}，"
         "若能编辑则提交，与处理回执一并留证。", read],
        raw, f"{event}后不得修改{field}。回查应保留此时的原值，对照不变，不能只看按钮和提示。",
    )
    if not submit:
        return
    operator = f"由{actor}" if actor else ""
    yield Example(
        f"{record}在编辑中{event}，旧页面{submit}{field}", "state_transition", setup,
        {**base, "窗口数": 2, "开始阶段": event + "前", "提交阶段": event + "后", "能否修改": False},
        [f"窗口甲{operator}在{event}前打开目标{record}，填入{field}新值，暂不{submit}。",
         f"窗口乙对同一编号完成{event}。独立读到已{event}后，记下当前{field}原值和变更时间。",
         f"回窗口甲，不刷新，直接尝试{submit}。保存结果与时间，验证请求发生在{event}以后。", read],
        raw, f"旧页面{submit}应被拦截。{field}仍是{event}后的原值，已{event}状态不得回退，对照不变。",
    )


def _imports(raw: str, rule: RowImport):
    name, key, atomic, show = rule.collection, rule.key, rule.atomic, rule.show_lines
    data = {"清单": name, "判重字段": key, "有效数据行": [1, 3], "重复数据行": [2, 4],
            "标记顺序": ["新甲", "重复乙", "新丙", "重复丁"]}
    setup = (f"在隔离环境现场合成{name}的四行数据，填写不同的非判重标记。仅使用已按实际口径确认的"
             f"{key}重复样本，其余字段全部有效。保存存量快照和源文件，不记录真实个人信息。")
    if rule.reject_all or rule.stopped:
        yield from _reject_batch(raw, rule, setup)
        return
    send = (f"按新甲、重复乙、新丙、重复丁的顺序一次导入{name}，留存源行位置和本批次编号，"
            "等待处理结束。各项可核对同一批次，重跑前恢复初态。")
    yield Example(
        f"{name}按{key}判重，逐行核实未写入的记录", "negative", setup, data,
        [send, f"按批次编号、{key}和标记独立查询第 2、4 个数据行，比较处理前后的存量明细，"
               "同时检查新增和覆盖，不能只看总条数。"],
        raw, f"第 2、4 个数据行已判定为{key}重复，不得写入。旧记录不能被这两行的新内容覆盖。",
        f"{key}在存量和文件内分别怎样判重，同组重复如何决定保留行？未核清前不指定哪条算重复。",
    )
    effect = "整批回滚" if atomic else "保留其他有效行"
    outcome = ("原文要求整批回滚，第 1、3 个数据行同样不得写入。四行均不能产生本批次新增记录。"
               if atomic else "第 1、3 个有效数据行均应写入并各自匹配原内容，不能因同批次重复而整批撤销。")
    yield Example(
        f"{name}夹有重复行时{effect}", "positive" if not atomic else "negative", setup, data,
        [send, "换入口按批次编号分别查第 1、3 个数据行的标记、字段与归属，"
               "再用四行的源文件核对清单增量，检查首条错误之后的有效行。"],
        raw, outcome,
    )
    if show is None:
        return
    if show:
        steps = ["打开该批次结果页面，将每个失败行号映射回原文件。逐个反查对应的标记和失败原因，"
                 "再查有效行是否被误列，排除把第几个错误当成行号。"]
        verdict = ("应列出第 2、4 个数据行所对应的源行号，不能漏报、错报，不把有效行当成重复行。"
                   "回滚影响和判重失败分开核对。" if atomic else
                   "失败行号应能逐一定位第 2、4 个数据行，不能漏报、错报，不能把第 1、3 个有效数据行列为失败。")
        question = "行号从哪一行开始，是否包含表头和空行？先按实际口径把数据行映射回源文件。"
    else:
        steps = ["在该批次的结果中展开失败明细，逐条检查列名和错误文字，查找是否暴露源文件中的行号。"]
        verdict = "结果中不得列出失败行号。只核对行号显示限制，不能据此要求隐藏整份结果。"
        question = ""
    yield Example(
        f"{name}核对批次结果的失败行号", "negative" if not show else "boundary", setup,
        {**data, "显示失败行号": show}, [send, *steps], raw, verdict, question,
    )


def _reject_batch(raw: str, rule: RowImport, setup: str):
    """只有一行重复，分别放在中间和末尾，能检出放过前几行或两条才拒绝的错误。"""
    name, key = rule.collection, rule.key
    for position in (2, 4):
        good = [n for n in range(1, 5) if n != position]
        data = {"清单": name, "判重字段": key, "有效数据行": good, "重复数据行": [position]}
        steps = [
            f"恢复初态，只让第 {position} 个数据行的{key}判重失败，其他三行有效，"
            f"一次导入{name}，记录批次编号、处理结果和完成时间。",
            "等批次结束，换入口按四个标记逐个查询并对照存量快照。查找提前落库、覆盖旧记录或部分放行。"
        ]
        outcome = (f"仅第 {position} 个数据行的{key}重复就应整批拒绝。四行都不得写入，"
                   "存量记录保持原状，不能只拒绝出错行。")
        question = f"{key}按存量还是文件内判重，怎样确认恰好一行重复？" if position == 2 else ""
        title = f"{name}仅第 {position} 行重复时整批拒绝"
        if rule.stopped:
            previous = list(range(1, position))
            data.update({"先通过校验的数据行": previous, "保留先通过记录": not rule.atomic})
            title = f"{name}第 {position} 行重复时停止导入，核对前 {position - 1} 行"
            steps[0] = (f"先用四行全有效的批次确认导入通路可用，再恢复初态。只让第 {position} 行的{key}重复，"
                        f"按源文件顺序一次导入{name}，记录批次编号。核实前 {position - 1} 行先通过校验，再触发重复。")
            compared = "前一行、重复行和后两行" if position == 2 else "前三行和末尾重复行"
            steps[1] = (f"核对批次是否停止，等待处理结束。换窗口按标记逐行查询，分别比对{compared}"
                        "的写入结果及存量快照。")
            effect = ("本批零新增，四行均未写入，先通过校验的记录也不保存。存量保持原状。" if rule.atomic
                      else f"先通过校验的 {position - 1} 行仍须各保存一次，不能将这部分记录一并撤销。")
            outcome = f"第 {position} 行的{key}重复时停止整批导入。" + effect
        yield Example(
            title, "boundary" if position == 2 else "negative",
            setup, data, steps, raw, outcome, question,
        )
        if position == 4 and rule.show_lines is not None:
            show = rule.show_lines
            yield Example(
                f"{name}整批拒绝后核对失败行号", "boundary", setup, {**data, "显示失败行号": show},
                [*steps, "打开批次结果页面，将显示的行号逐个映射回源文件。"], raw,
                "应列出第 4 个数据行对应的失败行号。" if show else "结果中不得列出失败行号。",
                "行号是否计入表头和空行，整批拒绝的其他有效行如何标识？" if show else "",
            )


def _reviews(raw: str, rule: ReviewedEdit):
    event, field, owner, review = rule
    setup = (f"在隔离环境准备两笔可以{event}的记录、一名有修改权限的操作人和一名{owner}。"
             f"记录两笔编号及各自的{field}原值，另备合法新值，每次只操作一笔。")
    data = {"字段": field, "原值": "样本甲", "新值": "样本乙"}
    read = f"换窗口按编号回查{field}的当前生效值和变更记录，同时核对另一笔的原值。"
    yield Example(
        f"{event}前直接修改{field}", "positive", setup, {**data, "阶段": event + "前"},
        [f"确认目标记录尚未{event}，将{field}改成新值并保存，记下保存时间。", read], raw,
        f"{event}前允许修改{field}，应读回新值，对照记录保持原值。",
    )
    yield Example(
        f"{event}后申请修改{field}交{owner}{review}", "state_transition", setup,
        {**data, "阶段": event + "后", "处理角色": owner, "处理动作": review},
        [f"完成{event}，重新读取此时的{field}原值。以操作人身份提交修改申请，记下目标编号和申请内容。",
         f"切换到{owner}身份，按同一编号在待办或申请记录中核对处理人、申请内容和处理状态，先不{review}。",
         read], raw,
        f"{event}后的{field}修改申请应交{owner}{review}。未{review}时生效值仍为原值，对照不变。",
        f"{review}通过后何时写入新值，驳回后怎样告知申请人？",
    )


def write_examples(raw: str) -> Iterator[Example]:
    item = write_policy(raw)
    if isinstance(item, RecordEdit):
        yield from _edits(raw, item)
    elif isinstance(item, ReviewedEdit):
        yield from _reviews(raw, item)
    elif isinstance(item, RowImport):
        yield from _imports(raw, item)
