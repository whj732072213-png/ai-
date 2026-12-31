"""复用原句的对象与数值。人工练习不作凭据，明确检查另由完整条款生成。"""
import re
from typing import NamedTuple

from app.requirement.analysis_reuse import pure_line
from app.requirement.source_scope import compact, mask_quotes
from app.requirement.write_policies import incomplete_stop, review_reference


def _usable(raw: str) -> str:
    text=compact(mask_quotes(raw))
    if (len(raw)>125 or "\n" in raw or re.search(r"\d\s+\d",raw)
            or re.search(r"[◇;？?。]|原先|仅限|背景|下期|除外|例外|示例|计划|是否|待定|待确认|取消了|历史|无需|不再|暂不|不要求",text)):
        return ""
    return text


_REVIEW = re.compile(
    r"(?:每[笔份张个]|同一[笔份张个])?([\u4e00-\u9fff]{2,10}?)(?:需要|需|必须)(?:由)?"
    r"(?:两|2)名不同的?([\u4e00-\u9fff]{2,10}?)(?:复核|审核|审批),"
    r"(?:两人|二人|双方)(?:都|均)通过后才(?:允许|能|可)([\u4e00-\u9fff]{2,9})"
)
_REDEEM = re.compile(
    r"(?:每[张笔个]|同一[张笔个])?([\u4e00-\u9fff]{1,10}?(?:券|票|码))在有效期内"
    r"(?:仅可|只能|限)(核销|验票|兑换|使用)(?:一|1)次,并发\2时(?:只能有|最多有|仅可有)(?:一|1)笔成功"
)
_NUMBER = re.compile(
    r"([\u4e00-\u9fff]{2,10}(?:单|申请|记录|请求)|工单|订单)(?P<trigger>创建|提交|受理|登记)成功后"
    r"(?:系统)?(?:须|需|应|必须)?自动(?:生成|分配)([\u4e00-\u9fff]{0,10}(?:编号|单号|流水号|业务号))"
)
_PAGE = re.compile(
    r"(?P<subject>[\u4e00-\u9fff]{0,15}(?:清单|列表|查询结果|搜索结果))"
    r"(?:(?:支持)?分页(?:展示|显示)?|按页展示)?,?(?:每页|单页)"
    r"(?:(?:最多|至多)(?:显示|展示)?|不超过|上限为)([1-9]\d{0,4})条(?:数据|记录)?"
)
_EXPIRY = re.compile(
    r"(订单|预订|预约单|交易单)(?P<trigger>创建|建立|生成)后([1-9]\d{0,3})(秒|分钟|小时)"
    r"(?:仍|还)?未(?:完成)?支付(?:时)?,?(?:系统)?自动(关闭|取消|作废)(?:该)?\1"
)
_ATOMIC = re.compile(
    r"(?:一旦|只要|若)?导入(?:文件|数据)(?:包含|含有|有)(?:无效|非法|错误)行,"
    r"整批(?:数据)?(?:都|均)?(?:不能|不得|不允许)写入,?并(?:展示|显示|列出)(?:无效|错误|非法)行号"
)
_COUPON = re.compile(
    r"(?:新用户|新客|新会员)(?:首次下单|首单)(?:可以|可)使用(?:一|1)张([\u4e00-\u9fff]{1,8}券),"
    r"(?:同一订单|同单)(?:不能|不可|不得)再?(?:叠加|同时使用)([\u4e00-\u9fff]{1,8}券)"
)
_FIELDS = re.compile(
    r"([\u4e00-\u9fff]{2,10}(?:申请|登记|单))需(?:要)?填写"
    r"([\u4e00-\u9fff]{2,9}(?:、[\u4e00-\u9fff]{2,9}){1,4}(?:和|及)[\u4e00-\u9fff]{2,9})"
)
_QUEUE = re.compile(
    r"(?:用户|会员|客户)?取消(预约|报名|预订)后,?(?:所有)?候补(?:人员|用户|成员|会员)?"
    r"按(报名|登记|申请|排队)时间(?:顺序|先后)(?:依次)?(递补|补位)"
)

def detailed(raw: str):
    """已匹配一个核对方向时才细化练习。口径或对象不完整则留用原有通用方法。"""
    text=_usable(raw)
    if not text:
        return
    if m := _REVIEW.fullmatch(text):
        obj,role,action=m.groups()
        return (
            f"隔离环境用四份等价的{obj}。准备{role}甲的两个登录账号，另备一名同名但人员标识不同的{role}乙。",
            (f"分开试甲通过一次、同一人甲换账号再通过、甲通过乙驳回、甲乙两人都通过。每次在下一步尝试{action}。",
             f"对照实际人员身份和节点历史，逐份核对{action}记录、操作人和时间。区分入口可见、允许操作与真正完成。"),
            f"人员身份按什么标识去重？其中一人驳回后如何处理？两人通过后还有哪些{action}条件？",
        )
    if m := _REDEEM.fullmatch(text):
        item,action=m.groups()
        return (
            f"在有效期内准备三张未使用的{item}，标为甲、乙、丙。每次{action}保留业务标识和独立请求号。",
            (f"先后对甲{action}两次。两个独立会话同时对乙发起{action}，再并发处理不同标识作对照，逐笔保存回执。",
             f"按{item}的标识回查实际生效的{action}笔数、权益余额和冲回记录，分开记录收到两份成功回执与发生两笔实际扣减。"),
            "并发成功按回执还是最终业务记录计数？重放同一请求的回执、超时重查及刚到期如何判断？",
        )
    if m := _NUMBER.fullmatch(text):
        obj,trigger,field=m.groups()
        return (
            f"在隔离环境准备两笔内容相同但原始标识不同的{obj}，编号字段留空。另保留一笔未完成记录。",
            (f"按原文的{trigger}成功条件分开办理甲乙两笔，记录回执中的{field}。刷新列表，重开甲的详情，切到乙再切回。",
             f"按原始标识回查{obj}，对照回执、列表和详情对应的{field}，记录空值、对调和重开变化，单列未完成样本。"),
            f"{field}应在哪一步可以查到？编号是否要求唯一，在哪个范围内核对？失败重试是否沿用原编号？",
        )
    if m := _PAGE.fullmatch(text):
        n=int(m[2])
        counts="、".join(f"{i} 条" for i in dict.fromkeys((0,n-1,n,n+1,2*n+1)))
        return (
            f"按单页上限 {n} 条，准备 {counts} 的隔离样本。保留完整编号清单，给相邻两条相同的排序值。",
            (f"固定筛选、排序和数据版本，从首页翻页到末页再返回。逐页记录条数与首尾编号，单列超过 {n} 条的页面。",
             "只汇总同一次向前翻页读到的编号，逐条对照完整清单查重复、漏项。切到空结果再返回，查旧数据残留。"),
            "排序值相同时怎样决定先后？每页允许少于上限吗？最后一页及总条数以哪份清单为准？",
        )
    if m := _EXPIRY.fullmatch(text):
        obj,trigger,amount,unit,action=m.groups()
        seconds=int(amount)*{"秒":1,"分钟":60,"小时":3600}[unit]
        return (
            f"用隔离时钟记录{obj}{trigger}时间。准备未支付、到点前已支付、支付与到期同一时刻三组样本，分开保留支付时间和通知时间。",
            (f"以{trigger}时刻为零点，分别到第 {seconds-1} 秒、第 {seconds} 秒、第 {seconds+1} 秒取样。核对临界前后支付状态和{action}任务。",
             f"按{obj}编号核对支付记录、任务触发时间戳和真正{action}的时间。单列迟到的支付通知，核对有无错关和重复处理。"),
            f"按哪个时钟和精度核对 {amount} {unit} 这个临界点？支付和到期同时发生以谁为准？从触发到{action}允许多长延迟？",
        )
    if _ATOMIC.fullmatch(text):
        return (
            "准备同一快照的两份导入文件，表头在第 1 行，第 2 行新增、第 3 行更新、第 4 行新增。乙只把第 3 行改为已知无效值。",
            ("分别导入甲、乙，保留原行号和任务标识。再把首尾两行同时改为无效，记录错误清单列出的所有行号。",
             "等待任务结束，按原标识逐行对照新增笔数及更新前后内容，记录实际写入了哪些行，查是否出现报错却部分落库。"),
            "以哪条记录确认回滚完成？行号从表头还是数据行开始算？空行是否计入，多个无效行要列全吗？",
        )
    if m := _COUPON.fullmatch(text):
        a,b=m.groups()
        if a==b:
            return
        return (
            f"用首次下单的新用户和已完成首单的用户作对照。商品金额满足两券门槛，先记下{a}和{b}的可用次数、余额。",
            (f"每轮恢复快照，先单独使用{a}、单独使用{b}，再按两种使用顺序尝试在同一订单叠加。另开次单记录差异。",
             "对照试算和提交后明细，核算最终优惠总额。按订单标识查看两张券的冻结、实际消耗和退回，单列扣了两张却只抵一张的情况。"),
            "首次下单以提交还是支付为准？两种使用顺序冲突时保留哪张券？取消或未支付后是否恢复资格？",
        )


def pending_trial(raw: str):
    """上游仍待核对的单句只给取样和回查方法。范围、授权和处理结果仍待补齐。"""
    text=_usable(raw)
    if incomplete_stop(text):
        return review_reference(text)
    if m := _FIELDS.fullmatch(text.removesuffix("等")):
        fields=re.split(r"[、和及]",m[2])
        if len(set(fields))!=len(fields) or any(len(f)<2 or re.search("或|可选|敏感|例外",f) for f in fields):
            return
        return (
            f"在隔离环境新建{m[1]}，用合成值填齐「{'、'.join(fields)}」并保留初始快照。",
            ("从相同快照开始，每轮只留空一个字段，依次试"+ "、".join(fields)+"。再试仅含空格及重新填齐的情况。",
             "分开核对保存草稿和正式提交时的提示、流程节点及实际保存内容。返回原单，查其余字段有没有被重置。"),
            "哪些字段在保存草稿时就必须填写，哪些在提交时检查？空格怎样处理？缺一项时如何提示、是否允许继续？",
        )
    if re.fullmatch(r"(?:用户|会员|客户)?取消(?:预约|报名|预订)后,?(?:所有)?候补人员按指定顺序递补", text):
        return (
            "准备同一场次的两位候补人员，分别在 09:00、09:05 报名。另设报名时间相同的对照。",
            ("取消一个已确认的名额，保留取消凭证和候补名单快照。", "按实际占位记录核对递补者，不预设按报名时间还是优先级。"),
            "指定顺序按什么字段确定？同一时刻如何处理？一次释放几个名额？",
        )
    if m := _QUEUE.fullmatch(text):
        activity,order,action=m.groups()
        return (
            f"同一场次设置候补甲、乙，{order}时间分别为 09:00、09:05。另备时间相同的两人，以及其他场次的候补作对照。",
            (f"先记下候补名单和剩余名额，取消一人的{activity}，复查{action}顺序。再取消一人并记录第二次变化。",
             "按人员和场次核对实际占用、通知和名单。将同一取消事件重放一次，记录重复占位、跨场次移动与同一时刻的处理。"),
            f"每次取消释放几个名额？按{order}时间先后怎样{action}，时间相同怎么排？候补超时未确认时要继续吗？",
        )


class ReviewPolicy(NamedTuple):
    """字段从完整原句取值。样本和追问不得参与条款匹配。"""
    kind: str
    values: tuple[str, ...]


_POLICIES = (
    ("number", _NUMBER), ("coupon", _COUPON), ("review", _REVIEW),
    ("fields", _FIELDS), ("redeem", _REDEEM), ("page", _PAGE),
    ("queue", _QUEUE), ("expiry", _EXPIRY), ("atomic", _ATOMIC),
)
_NON_LITERAL = re.compile(
    r"不|免于|未确认|或|可选|酌情|原则|可能|建议|下期|下版|仅供|参考|如果|除非|等$|至少|禁止|无须|"
    r"敏感|示范|任意|暂|尚未|仅当|以外|无需|原来|原有|旧版|历史|草案|现状|计划|待核|变更前|不得|"
    r"^若|^原系统|^旧|^仅|^当|^可|^未来|^过去|^否|即将|任选|其一|仅需|选填|任一|包含|除外"
)


@pure_line
def review_policy(raw: str) -> ReviewPolicy | None:
    """只识别整句明确约束。通用提示、编辑过的说明、角色名里的限定词均不能授予判定。"""
    if len(raw) > 125 or not any(key in raw for key in (
        "成功后", "首", "通过后", "填写", "并发", "每页", "单页", "候补", "支付", "导入",
    )):
        return None
    text = _usable(raw)
    if not text:
        return None
    for kind, pattern in _POLICIES:
        match = pattern.fullmatch(text)
        if not match:
            continue
        values = match.groups()
        if any(_NON_LITERAL.search(v) for v in values):
            return None
        if kind == "fields":
            if not re.fullmatch(r"[^和及、]+(?:、[^和及、]+){1,4}[和及][^和及、]+", values[1]):
                return None
            fields = re.split("[、和及]", values[1])
            if len(set(fields)) != len(fields) or any(len(x) < 2 for x in fields):
                return None
            values = (values[0], *fields)
        elif kind == "coupon":
            if values[0] == values[1]:
                return None
            values = (re.match("新用户|新客|新会员", text)[0], *values)
        elif kind == "queue":
            values = (next((a for a in ("用户", "会员", "客户") if text.startswith(a)), "用户"), *values)
        return ReviewPolicy(kind, values)
    return None


def review_dimensions(rule: ReviewPolicy):
    """同一清单的每页上限和同一起点的超时行为需要跨句核对。"""
    if rule.kind == "page":
        name, cap = rule.values
        yield f"{name}单页上限", (cap,)
    elif rule.kind == "expiry":
        obj, trigger, count, unit, action = rule.values
        seconds = int(count) * {"秒": 1, "分钟": 60, "小时": 3600}[unit]
        yield f"{obj}{trigger}后未付款的自动处理", (seconds, action)
