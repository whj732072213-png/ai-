"""给未拆解原文提供可选的取证方法。只返回演练建议，不产生业务结论或授权。"""
import re
from typing import NamedTuple

from app.requirement.analysis_reuse import pure_line
from app.requirement.source_scope import compact, mask_quotes
from app.requirement.review_trials import detailed
from app.requirement.write_policies import review_reference


class Guide(NamedTuple):
    sample: str
    steps: tuple[str, str]
    question: str

    def direction(self) -> str:
        return "\n".join(("补写参考　" + self.sample, "1. " + self.steps[0], "2. " + self.steps[1],
                          "待确认　" + self.question))

    def preview(self) -> dict:
        return dict(sample=self.sample, steps=list(self.steps), question=self.question)


# 同一组信号须出自同一个原文片段。这里的数量和角色仅用于准备对照样本。
_IMPORT = Guide(
    "在隔离库准备两份同版文件。甲含三行有效数据，乙只把中间一行改成已知无效值。",
    ("给每行加演练标记并保留原始行号，分两次导入，每次都从同一快照开始。",
     "按标记逐行查找新增或更新记录，对照错误清单，记录实际写入了哪些行。"),
    "以哪份记录确认写入或回滚已结束？错误行号是否计算表头和空行？",
)
_REVIEW = Guide(
    "在隔离流程复制三份同内容单据，准备甲乙两个身份不同的演练账号。",
    ("分别试一人只操作一次、同一人操作两次、两人按规定分别操作。保留每次反馈。",
     "逐笔回查节点、实际处理人和下一步是否可用。用人员标识核实身份，排除同名或同人换账号。"),
    "人员身份如何判定？缺少一人、其中一人未通过时分别停在哪个节点？",
)
_DISCOUNT = Guide(
    "按原文的适用条件准备模拟订单，再改动一项条件作对照。记录初始金额和各项优惠的可用状态。",
    ("先单独使用每项优惠，再尝试叠加，交换两项的使用顺序。每次恢复初始数据。",
     "按订单号对照试算、提交后的优惠明细和剩余可用次数，记录每一步的差额。"),
    "改换使用顺序后，如何核实最终生效的优惠和未使用的权益？",
)
_RACE = Guide(
    "仅在隔离环境准备同一业务标识的两次操作，另留一笔不同标识的对照。",
    ("先后执行两次，再恢复初态，用两个独立会话并发执行。分别保留原始回执。",
     "按标识逐笔回查实际生效的记录和后续冲回，区分返回成功次数和业务生效次数。"),
    "以哪份记录确认最终结果？若其中一笔等待或超时，何时回查？",
)
_PAGE = Guide(
    "在隔离清单中固定筛选和排序，准备刚好一页、再多一条和空结果三组记录。先保留全部标识。",
    ("从首页逐页翻到末页再返回，逐页记下数量与首尾标识。保持查询条件和数据版本一致。",
     "将翻页结果按标识与原始清单比对，查找重复、漏项和上一组残留的记录。"),
    "排序值相同时按什么顺序展示？以哪份完整清单核对翻页结果？",
)
_DEADLINE = Guide(
    "在隔离环境用可控时钟准备独立记录。核实起算事件，分别保留前置动作已完成和未完成的样本。",
    ("分别推进到临界点之前、恰好到点和刚刚超过，保存触发与处理时间戳。",
     "按业务标识回查状态历史与任务明细，区分条件成立、实际执行和界面刷新的时间。"),
    "以什么时钟和精度核实到点？任务调度和状态变更之间允许多少延迟？",
)
_NUMBER = Guide(
    "在隔离环境准备两笔内容相同、可独立追溯的业务，保存操作前的记录快照。",
    ("分开触发编号生成，保留每次回执及对应业务的原始标识。",
     "重新打开两笔记录，按独立标识回查编号，逐笔对照回执、列表和详情。"),
    "以哪个标识关联业务与编号？编号是否需要唯一，若需要，在哪个范围内比较？",
)
_CALCULATION = Guide(
    "在隔离环境选取已人工复算的样本，保留原始明细、计算口径和逐项参考值。",
    ("固定适用期间与输入版本，记录每项计算的中间值和最终值。",
     "按对象和期间逐项对照手工结果，列出首个差异和后续影响，核对是否有正负差额相抵。"),
    "以哪份手工样本为准？逐项与合计使用怎样的精度、取整和误差要求？",
)
_TOPICS = (
    (r"导入", r"(?:无效|非法|失败|错误|异常)(?:数据)?行|行(?:数据)?(?:无效|非法|校验失败)|部分失败", _IMPORT),
    (r"双人|两[人名]|(?<![\d.])2[人名]", r"审核|审批|复核|签字|签批", _REVIEW),
    (r"叠加|同享|共用|同时使用|互斥", r"优惠|折扣|折价|抵用|满减|代金券|新人券", _DISCOUNT),
    (r"并发(?!控制|配置|开关|数|量)|同时提交|同时请求", r"同一|相同|重复|仅一次|只能有一", _RACE),
    (r"每页|分页|翻页", r"清单|列表|展示|显示|记录|条数", _PAGE),
    (r"\d+(?:分钟|小时|秒)", r"超时|自动(?:关|取消|作废|失效)|到期", _DEADLINE),
    (r"编号|单号|流水号|业务号|序列号", r"(?:生成|分配)\w{0,10}(?:编号|单号|流水号|业务号|序列号)", _NUMBER),
    (r"手工|人工", r"(?:计算结果|核算样本|对账结果|复算).{0,16}(?:一致|对比|核对|相符|差异)", _CALCULATION),
)


@pure_line
def guide_for(raw: str) -> Guide | None:
    """只在原文范围和资格已由上游核实后调用。多种主题同时出现时留给人工拆分。"""
    if len(raw) > 125 or "\n" in raw:
        return None
    text = compact(mask_quotes(raw))
    if re.search(r"[;。?]|示例|例如|假设|待确认|暂不|计划|原先|背景|除外|仅展示|仅显示|文案|按钮名", text):
        return None
    if reference := review_reference(text):
        return Guide(*reference)
    matches = [hint for topic, detail, hint in _TOPICS if re.search(topic, text) and re.search(detail, text)]
    if len(matches) != 1:
        return None
    example = detailed(raw)
    return Guide(*example) if example else matches[0]
