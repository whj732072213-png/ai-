"""把可直接验证的约束与待确认的口径分开。输入为合成样本，预期仍绑定完整原句。"""
from collections.abc import Iterator

from app.casegen.scenario import Example
from app.requirement.review_trials import review_policy


def _number(doc, trigger, field):
    setup = f"在隔离环境准备两笔内容相同、原始标识不同的{doc}。记录操作前快照，留空{field}。另备一笔未完成的记录作对照。"
    ask = f"{field}在何时可查，是否要求唯一，失败重试是否沿用原编号？"
    for key in ("甲", "乙"):
        yield Example(
            f"{doc}{trigger}成功后自动生成{field} · {key}", "positive", setup,
            {"业务标记": key, "触发": trigger + "成功", "人工填号": False},
            [f"单独{trigger}{doc}{key}，保留成功凭证和原始标识。没有成功凭证时此项不作结论。",
             f"等待生成流程结束，按原始标识重开{key}，按该单的{field}对照生成记录、回执、刷新后的列表与详情。换单再切回，单列错配和空值。"],
            outcome=f"{key}须有系统自动生成且与本单对应的{field}。未生成、要求手填、错关联均不符合。",
            question=ask,
        )


def _coupon(actor, first, second):
    setup = f"在隔离环境准备符合两种券各自门槛的{actor}首次订单。先单独试算两种券，再用已完成首单的用户试次单，仅记录差异。每轮恢复资格、券余额和订单快照。"
    ask = "首单按提交还是支付认定？叠加冲突时保留哪张券？取消后如何恢复资格？"
    for seq in ((first,), (first, second), (second, first)):
        pair = len(seq) == 2
        order = " → ".join(seq)
        yield Example(
            f"{actor}首单使用顺序 · {order}", "negative" if pair else "positive", setup,
            {"首次下单": True, "同一订单": True, "选券顺序": list(seq), "每种张数": 1},
            [f"记录两券可用次数，按 {order} 依次选券并试算，再尝试提交，留存订单标识。",
             "按订单核对最终优惠总额、券的冻结、消耗与退回。另查两券均扣减却只抵一张的情况。"],
            outcome=(f"同一订单不能同时享受{first}和{second}，不限定保留顺序。"
                     if pair else f"符合条件的{actor}首单可使用一张{first}，优惠明细应能核实该券生效。"),
            question=ask,
        )


def _review(doc, role, action):
    setup = f"隔离环境每项用独立{doc}。准备{role}甲的两个账号和同名但人员标识不同的乙，确认其他条件相同。"
    ask = f"人员按什么标识去重？驳回后如何重提？两人通过后还有哪些{action}条件？"
    for label, events, count in (
        ("一人通过", ["甲通过"], 1),
        ("同一人换账号", ["甲通过", "甲换账号再通过"], 1),
        ("一人驳回", ["甲通过", "乙驳回"], 1),
        ("两人都通过", ["甲通过", "乙通过"], 2),
    ):
        yield Example(
            f"{doc}{action}前的复核 · {label}", "positive" if count == 2 else "negative", setup,
            {"复核顺序": events, "通过人数": count, "角色": role},
            [f"按{'、'.join(events)}操作。每一步保留节点记录，按人员标识核对实际通过人数。",
             f"尝试{action}，按{doc}编号重查操作权限、流转节点和{action}记录，按操作人和时间区分按钮可见、允许操作与实际生效。"],
            outcome=(f"两名不同的{role}都通过，满足{action}的双人必要条件。其他门槛另查。"
                     if count == 2 else f"有效通过人数不足两名，不能{action}，不得产生本次{action}的生效记录。"),
            question=ask,
        )


def _fields(doc, *names):
    setup = f"在隔离环境新建{doc}，为{'、'.join(names)}分别准备合规的合成值。每轮恢复同一快照。"
    ask = "保存草稿和正式提交分别在哪一步校验？纯空格如何处理，缺项时如何提示和继续？"
    examples = {"目的地": "示例园区", "出发时间": "次日 09:00", "返回时间": "次日 17:00"}
    for missing in (None, *names):
        label = f"只留空{missing}" if missing else "全部填齐"
        yield Example(
            f"{doc}填写完整性 · {label}", "negative" if missing else "positive", setup,
            {"填写": [n for n in names if n != missing], "留空": [missing] if missing else [],
             "合成输入示例": {n: ("" if n == missing else examples.get(n, f"符合{n}要求的示例值")) for n in names}},
            [f"按要求录入各项，本轮{label}。记录输入快照和表单标识。",
             "分别查看草稿及正式提交的提示、节点和实际值。另试纯空格再重新填齐，复查其余字段原值。"],
            outcome=(f"缺少{missing}时不满足填写完整性要求，不能当作已填齐。"
                     if missing else f"{'、'.join(names)}均有有效值，符合这组字段的填写要求。"),
            question=ask,
        )


def _redeem(item, verb):
    setup = f"隔离环境准备有效期内、尚未{verb}的{item}，两次操作使用独立请求号和相同的业务标识。另用不同标识并发尝试，单列对照结果。"
    ask = "按回执还是最终记录确认成功？同一请求重放、到期瞬间和延迟回执怎么核对？"
    for mode in ("先后", "并发"):
        yield Example(
            f"同一{item}{mode}{verb}两次", "idempotency", setup,
            {"模式": mode, "同一标识": True, "请求号": ["试验甲", "试验乙"], "生效上限": 1},
            [(f"用两个会话在同一时刻发起{verb}，记录两次请求的开始和结束时间，确认发生重叠。"
              if mode == "并发" else f"先完成甲的{verb}，确认已生效后再用乙请求同一标识。"),
             f"保留两张回执，按{item}标识核对成功流水、实际{verb}笔数与权益余额，分开核对成功回执、扣减和冲回。"],
            outcome=f"同一{item}在有效期内最多一笔{verb}成功。成功流水和实际生效次数都不能超过一次。零成功仍须核实前置条件。",
            question=ask,
        )


def _page(name, cap):
    n = int(cap)
    setup = f"在隔离环境固定{name}的筛选、排序与数据版本，预存完整编号清单。准备相同排序值的相邻记录。"
    ask = "排序值相同时以什么字段确定先后？用哪个快照核对完整列表和总数？"
    for size in dict.fromkeys((0, n - 1, n, n + 1, 2*n + 1)):
        yield Example(
            f"{name}每页上限 · 共 {size} 条", "boundary", setup,
            {"总记录": size, "单页上限": n, "最少非空页": (size+n-1)//n},
            [f"加载 {size} 条符合条件的记录。从首页逐页向后，记录每页实际数量和首尾编号，再返回首页。",
             "只汇总首次向前翻页的编号，对照快照查漏项和重复。切到空结果再返回，查旧数据残留。表头与占位行不计数。"],
            outcome=(f"任一页实际记录均不得超过 {n} 条，少于上限本身不算超限。"
                     if size else "当前结果为空，实际记录应为 0 条，不得显示上次查询的记录。"),
            question=ask,
        )


def _queue(actor, activity, order, action):
    setup = f"在隔离环境选同一场次的两名合格候补人员，除{order}时间外资格相同。另备时间相同的两人和其他场次作对照。"
    ask = f"每次取消释放几个名额？{order}时间相同时如何排序，超时未确认时怎么处理？"
    for early, late in (("甲", "乙"), ("乙", "甲")):
        yield Example(
            f"取消{activity}后按{order}时间{action} · {early}在先", "state_transition", setup,
            {"候补顺序": [early, late], "09:00": early, "09:05": late},
            [f"同日 09:00 为{early}办理{order}，09:05 为{late}办理{order}，核对候补时间戳。让{actor}取消已成功的{activity}。",
             f"按场次、人员标识和生效记录核对{action}顺序，第二次释放名额后再查。另重放首次取消事件，单列重复占位、跨场次和同刻处理。"],
            outcome=f"触发{action}时，先{order}的{early}应排在{late}之前，交换两人的{order}时间后顺序也应交换。",
            question=ask,
        )


def _expiry(obj, trigger, amount, unit, action):
    seconds = int(amount) * {"秒": 1, "分钟": 60, "小时": 3600}[unit]
    setup = f"隔离环境使用可控时钟，从{obj}{trigger}时刻计时。准备独立样本，排除其他{action}原因。另备支付与到期同刻的对照，分开记录入账时间、通知时间和重复处理，等待口径确认。"
    ask = f"临界点按哪个时钟和精度计时？支付与到期同刻以谁为准？从触发到{action}允许多长延迟？"
    for label, paid, at in (("到期前未支付", False, seconds-1), ("到期仍未支付", False, seconds),
                             ("到期前已支付", True, seconds)):
        expected = (f"到期前已支付，不能因本条未支付超时规则{action}{obj}。" if paid else
                    f"尚未达到 {amount} {unit}，不得因本规则提前{action}{obj}。" if at < seconds else
                    f"到期仍未支付应触发自动{action}，任务处理完毕后回查{obj}须已{action}。")
        yield Example(
            f"{obj}{trigger}后 {amount} {unit} · {label}", "boundary", setup,
            {"基准": trigger, "观测秒": at, "到期前支付": paid, "超时秒": seconds},
            [(f"在第 {seconds-1} 秒确认支付已入账。" if paid else "保持未支付。") + f"推进到第 {at} 秒，记录支付和{action}状态。",
             (f"核对{action}任务是否已提前触发，保留时钟和状态记录。" if at < seconds else
              f"再到第 {seconds+1} 秒取样，查任务触发和最终处理时间。按{obj}编号复核，未处理完先标待查。")],
            outcome=expected, question=ask,
        )


def _atomic():
    setup = "准备独立临时库，记录原值。表头在第 1 行，第 2 行新增、第 3 行更新、第 4 行新增。先用全部合规的有效文件试导并还原快照，再用已确认的无效值。"
    ask = "无效行号是否计入表头和空行？以哪份记录核实导入或回滚已结束？"
    for lines in ([3], [2, 4]):
        labels = "、".join(str(i) for i in lines)
        yield Example(
            f"整批拒绝并定位第 {labels} 行", "negative", setup,
            {"表头行": 1, "源文件无效行": lines, "对应数据行": [i-1 for i in lines], "新增数": 0, "更新数": 0},
            [f"只把第 {labels} 行改为无效值，保留其他有效行。提交整批并记录任务号。",
             "等待导入结束，逐行核对新增标识和原记录值。将提示的行号按表头口径映射回源文件。"],
            outcome=f"整批零新增、零更新，原值不变。错误清单应能定位到源文件第 {labels} 行，无效行须全部列出，有效行不得误报。",
            question=ask,
        )


_BUILDERS = dict(number=_number, coupon=_coupon, review=_review, fields=_fields, redeem=_redeem,
                 page=_page, queue=_queue, expiry=_expiry, atomic=_atomic)


def review_examples(raw: str) -> Iterator[Example]:
    rule = review_policy(raw)
    if rule:
        yield from _BUILDERS[rule.kind](*rule.values)
