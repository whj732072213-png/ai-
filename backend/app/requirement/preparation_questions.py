"""让待确认项能回到具体依据。问题只供人工回答，不参与业务规则或测试判定。"""
import re

from app.requirement.business_controls import not_decided
from app.requirement.calculation_rules import mixed_proration_basis
from app.requirement.appearance_scope import appearance_only
from app.requirement.source_scope import mask_quotes


_NUMBER = r"(?:\d{1,5}(?:\s*[.．]\s*\d{1,5}){0,4}|[零〇一二三四五六七八九十百两]{1,8})"
_REFERENCE = re.compile(
    rf"第\s*{_NUMBER}\s*(?:章|节|条|款)(?!记录|申请|数据|订单|消息|标题|文案|列表|明细)"
    rf"|(?:附录|(?<![报列])表)\s*(?:[A-Za-z]{{1,3}}\s*[.．\-—－]?\s*)?{_NUMBER}"
    r"|附录\s*[A-Za-z]{1,3}(?![a-zA-Z])"
)
_CITATION = re.compile(r"(?:依据|参照|参考|按照?|详见|见|以|依照|根据|参见|引用|未提供|缺少|缺失|未附|暂缺|未给出|另行补齐)")
_AS_SHOWN = re.compile(r"(?<![例比])如\s*(?:" + _REFERENCE.pattern + r")\s*所[示列述]")
_AMOUNT = re.compile(r"价差|金额|费率|利息|扣款|结算|汇率|差额|补贴|退款|返利|计算")
_DECISION = re.compile(r"((?:是否|能否|可否|需不需要)[\u4e00-\u9fff]{2,36}?)(?:仍?待确认|待定|尚未明确|另行确认)[？?]?")
_DEFERRED = re.compile(r"([\u4e00-\u9fff]{2,24}(?:规则|标准|口径|条件|方案))(?:另行评审|另行确认|待补充|尚未确定|待确认)")


def context_question(row: str) -> str:
    """只有背景时追问目标。背景中的问题不决定新流程、时限或操作。"""
    if not 4 <= len(row) <= 180:
        return ""
    masked = mask_quotes(row)
    if not re.search(r"风险|问题|未定|还没定|待定|重复|多次|遗漏|异常", masked):
        return ""
    if re.search(r"(?:重复|多次|多笔).{0,6}(?:扣款|扣费|支付|入账|退款|打款|转账|放款)", masked):
        return f"「{row}」本次希望达到什么目标？同一业务在重试或迟到回执后允许几笔实际进出账，用哪个标识和哪份流水核对？"
    if re.search(r"退款|退钱|退回款项|退票|冲正|返款", masked):
        return f"「{row}」本次希望达到什么目标？请区分申请能否受理、何时允许实际退款，以及用哪份资金流水确认结果。"
    return ""


def _operation_question(row: str, masked: str) -> str:
    """只细化提问所需的信息。提到选项、数值或例外不代表已经采纳。"""
    vague = re.search(r"尽快|及时|尽早|越快越好|第一时间", masked)
    exception = re.search(r"特殊处理|另(?:行|外)处理|特殊对待|例外处理", masked)
    if vague or exception:
        topics = []
        if vague:
            topics.append("从哪个事件起算，最迟何时完成，以哪条记录的时间为准？")
        if channel := re.search(r"(大客户|重点客户|签约客户|会员|企业用户)(?:可|可以|能)(?:走|使用|进入)(特殊通道|专属通道|绿色通道)", masked):
            topics.append(f"{channel[1]}如何识别，由谁核实？{channel[2]}的处理步骤和时限与普通通道有何不同？")
        elif exception:
            topics.append("特殊对象如何识别，与普通对象的处理有何不同？")
        return f"「{row}」" + "".join(topics)
    if re.search(r"并非所有|不是所有|并不全是", masked):
        return f"「{row}」具体开放范围由什么条件决定？请各举一个可用和不可用的实例。"
    if re.search(r"无法默认|不能默认|不可默认|不得默认", masked) and re.search(r"开|关|允许|授权|启用", masked):
        return f"「{row}」哪些对象在开放范围内？没有配置时开关默认是什么状态，单独配置后又以什么为准？"
    if not re.search(r"是否|能否|要不要|可否|[？?]", masked):
        return ""
    if re.search(r"失败|超时|异常", masked) and re.search(r"补偿|重试|重发|补发|重推|回滚", masked):
        return f"「{row}」哪些失败需要处理，何时停止？原请求晚到或已成功时，用什么标识防止重复处理？"
    if re.search(r"(?:\d+|[一二三四五六七八九十]+)\s*(?:秒|分钟|小时|天|日|工作日)", masked):
        return f"「{row}」这是本期约定还是备选时限？从哪个事件起算，在哪个时点算完成，恰好到期如何判定？"
    if re.search(r"是否允许|是否可以|有无权限|能否(?:申请|操作|提交|上传|修改|撤销|查看|作废|删除)", masked):
        return f"「{row}」适用于哪些角色和状态？允许和拒绝后分别能查到哪些变化？"
    return ""


def question_for(row: str) -> str:
    if len(row) > 180:
        return ""
    masked = mask_quotes(row)
    if (visual := appearance_only(row)) and not visual.specified:
        return visual.question(row)
    if mixed_proration_basis(row):
        return "「" + row + "」应按月份还是日历天数折算？请核对不足整月的部分和闰年使用的分母。"
    if _AS_SHOWN.search(masked) or (_CITATION.search(masked) and _REFERENCE.search(masked)):
        detail = ("请补齐计算依据、输入取值和一组可复算的示例。" if _AMOUNT.search(masked)
                  else "请补齐适用条件、对应条目和可核对的预期。")
        return f"「{row}」引用的是哪个版本？{detail}"
    if topic := _operation_question(row, masked):
        return topic
    if not_decided(masked):
        if re.search(r"代理|代办|代岗",masked):
            return f"「{row}」代理是否继承该权限？请明确授权人、适用范围、有效期和撤销后的处理。"
        return f"「{row}」由谁决定？请分别说明允许和禁止时可观察的结果。"
    if m := _DECISION.fullmatch(row):
        return f"「{m[1]}」的结论是什么？请说明适用条件和可观察的结果。"
    if m := _DEFERRED.fullmatch(row):
        return f"「{m[1]}」何时确定？请补充本期适用范围和确认后的依据。"
    return ""
