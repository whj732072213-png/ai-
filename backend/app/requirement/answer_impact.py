"""评审答复的只读设计建议。关联依据只来自当前问题、答复和同需求的材料。"""
import re
from collections import Counter
from difflib import SequenceMatcher

from app.requirement.related_checks import incompatible


# 只有来源相同时才做文字匹配。相似词是查找线索，不是用例已覆盖规则的证据。
_UNDECIDED = re.compile(
    r"[?？]|是否|可能|也许|暂定|待定|待(?:产品|业务|开发|主管)?(?:确认|定夺|澄清|讨论|核实|明确|评审|答复|补充)|"
    r"不知道|不确定|待业务定|待产品定|暂时按|先估算|未定|没定|未确认|未决定|未明确|没说|不清楚|再议|另议|尚无|考虑|建议|假设|或者|二选一|视情况|再看|TBD|TODO",
    re.I,
)
_COMMON = re.compile(r"^(?:检查|确认|需要|如何|要求|可以|一次|仍然|同一|不可|禁止|不同|记录|成功|失败|首次|再次|重复|允许|处理|不能|[的时在和与为后前后是否]+)$")


def common_terms(source: str, target: str) -> list[str]:
    """长句仅用局部连续原词解释关联。过滤纯数字，不能因为金额相同认作同一条规则。"""
    matcher = SequenceMatcher(None, source[:2000], target[:1600])
    words = []
    for start, _, length in matcher.get_matching_blocks():
        if length < 2:
            continue
        for word in re.findall(r"[\u4e00-\u9fff]{2,}|[a-zA-Z][a-zA-Z_]{2,}", source[start:start + length]):
            word = word.strip("，。的和与是在需该为")
            if len(word) > 1 and not _COMMON.fullmatch(word) and word not in words:
                words.append(word[:20])
    return sorted(words, key=len, reverse=True)[:3]


def answer_context(questions, index: int, linked: list[dict]) -> dict:
    q = questions[index - 1]
    question, answer = q["question"], q["answer"]
    unique = Counter(item["question"] for item in questions)[question] == 1
    task = next((row for row in linked if row["question"] == question), None) if unique else None
    blocked = ""
    if not unique:
        blocked = "问题文字重复，无法确定答复归属。请先区分问题并保存。"
    elif not answer:
        blocked = "请先记录答复并保存。"
    elif _UNDECIDED.search(answer) or len(answer.strip("。！ ")) < 2:
        blocked = "答复仍有疑问或条件不完整。请写清适用对象和处理方式后再采纳。"
    return {
        "question": question, "answer": answer, "clarification": task, "blocked": blocked,
        "rule": "" if blocked else answer,
    }


def _observable(text: str) -> tuple[str, str]:
    """按对象选取观察位置，避免从一句答复虚构允许、拒绝或时限。"""
    if _PARTIAL.search(text) and "退票" in text and re.search("同房(?!型)|同住|床位|整间房", text):
        return "部分退票与同房占用", (
            "按票号分别查退票人和同房留住人的状态。核对人数、床位和整间房的占用变动，另用独立样本对照整单全退。"
        )
    if re.search("退款|出款|放款|退回款|退款单", text):
        return "退款受理与实际出款", "分别查申请状态、实际出款和重试流水，按同一单号核对生效时点与笔数。"
    if re.search("核销|兑换|回执去重", text):
        return "同一对象的触发与完成", "按原标识核对触发时间、回执与最终状态，再用另一标识和迟到回执交叉检查。"
    if "导出" in text and re.search("文件|名单|表格|报表", text) and not re.search(
        "接收端|外部|第三方|发送|同步至|同步到", text
    ):
        return "导出范围与更新时点", "保留旧文件，只修改一行再导出，逐行比对新旧文件、列表和实际计数。"
    if re.search("同步|发送|通知|周期", text):
        return "触发时刻与接收结果", "对照同步或发送的起算时间、触发来源和模拟接收端记录，检查重试后的次数与最终值。"
    if re.search("库存|名额|配额|超配", text):
        return "逐笔归属与剩余量", "比对各分项操作前后的占用、释放与剩余量，单独核对同组的另一条记录。"
    if re.search("审批|复核|审核|权限|代办|角色|查看|导出", text):
        return "办理人与适用范围", "固定同一对象，只切换身份或状态。对照入口、实际返回内容与操作记录。"
    if re.search("付款|定金|尾款|差价|扣|金额|费用|计费|工资|薪资", text):
        return "生效条件和实际金额", "用相同基数分别核对适用和不适用的记录，独立复算并核对逐笔明细。"
    if re.search("时限|分钟|小时|秒|截止|工作日|超时|生效", text):
        return "起止时间与边界", "固定起算点，在临界值前、当时、之后按时间戳和最终记录逐次核对。"
    return "适用条件与例外", "在原问题的适用条件内外各验证一次，重开同一记录并对照实际结果。"


# 问题里的具体动作优先于背景和共用名词。例如“回执前能否退款”不应改动同票核销断言。
_FOCUS = (
    "退款|退回款|退费", "补差|差价", "定金|订金", "尾款", "出款|放款", "审批|审核|复核",
    "库存|配额|名额|占用池", "重试|补偿|补发", "去重|重放|重复|乱序", "人工|手动", "同步|发送|通知",
    "核销|兑换", "计算|收取|扣费", "提交|保存", "导出|下载", "权限|可见|查看",
)


def _primary_action(question, answer):
    for text in (question, answer):
        for pattern in _FOCUS:
            if re.search(pattern, text):
                return pattern
    return None


_PARTIAL = re.compile(
    r"部分(?:退票|退订|退款|退单)|(?:只|仅)退[一1](?:张|人|名|位)|"
    r"(?:同房(?!型)|同住).{0,12}(?:仍有|留|继续)|(?:只|仅)(?:给|为).{1,8}退票|"
    r"(?:只|仅)[一1](?:名|位|个)?(?:乘客|游客|旅客|人)退票"
)
_FULL = re.compile(r"整单(?:全部)?退|全退|全部退票|全单退|所有(?:乘客|游客|旅客)均?退票")


def _scope_mismatch(topic: str, target: str) -> str:
    """不把场景操作、他单或同义词当成改写证据。多分支同时出现时只提示核对。"""
    if incompatible(topic, target, require_match=True):
        return "对象编号无法一一对应，请按同一笔记录核对。"
    for a, b, reason in (
        ("接站|签到", "期票|兑换", "接站登记和期票核销需要分别回查。"),
        ("定金", "尾款", "定金与尾款的适用阶段不同。"),
    ):
        if ((re.search(a, topic) and re.search(b, target))
                or (re.search(b, topic) and re.search(a, target))):
            return reason
    if not re.search("退票|退订|退款|退单|全退|释放", topic):
        return ""
    requested = {key for key, pattern in (("部分退票", _PARTIAL), ("全退", _FULL)) if pattern.search(topic)}
    if requested:
        actual = {key for key, pattern in (("部分退票", _PARTIAL), ("全退", _FULL)) if pattern.search(target)}
        if (len(requested) != 1 or requested != actual
                or re.search(r"不(?:是|含|包括|适用)?(?:部分退|全退|整单退)|非全退", topic + " " + target)):
            return "部分退票与全退需分开判断。请核对前置条件和步骤，本项不预填替换内容。"
    if re.search("同房(?!型)|同住", topic) and "同房型" in target and not re.search("同房(?!型)|同住", target):
        return "同一房型不能证明两人同住一间房。请核对具体房间和乘客。"
    return ""


def advise(context: dict, rows: list[dict], *, conditions: dict[str, str] | None = None) -> None:
    """为候选按答复命中、问题命中、仅同需求排序。未匹配项必须保留可见。"""
    question, answer = context["question"], context["answer"]
    topic = question + "。" + answer
    title, method = _observable(topic)
    # 不截短用户结论。过长答复交由人另写预期，原答复始终在上方展示。
    proposed = (answer.rstrip("。") + "。" + method) if len(answer) <= 850 else ""
    context["check"] = ("核对" + title + "。" + proposed) if proposed and not context["blocked"] else ""
    for rule in context["rules"]:
        rule["terms"] = common_terms(topic, rule["text"])
    primary = _primary_action(question, answer)
    priority = {}
    for row in rows:
        text = row["label"] + " " + row["expected"]
        if reason := _scope_mismatch(topic, text + " " + (conditions or {}).get(row["key"], "")):
            row.update(action="review", proposed="", reason=reason, scope_check=True)
            priority[row["key"]] = -1
            continue
        direct = common_terms(answer, text)
        question_terms = common_terms(question, text)
        terms = list(dict.fromkeys(direct + question_terms))
        # 问题与答复都出现的同一对象，优先于两处各有一个弱匹配。
        priority[row["key"]] = sum(len(t) ** 2 for t in direct + question_terms)
        if terms and (not primary or re.search(primary, text)):
            priority[row["key"]] += 1000
            row["reason"] = "与问题或答复同提「" + "、".join(terms[:3]) + "」，请对照原预期。"
            row["action"] = "edit"
            row["proposed"] = proposed
        else:
            row["reason"] = (
                f"同提「{terms[0]}」，但业务动作不同，不直接替换预期。"
                if terms else "同一需求，未找到明确共用条件。请人工核对是否受影响。"
            )
            row["action"] = "review"
            row["proposed"] = ""
        if context["blocked"]:
            row.update(action="review", proposed="")
    rows.sort(key=lambda row: -priority[row["key"]])
    if not context["blocked"]:
        first_unknown = next((i for i, row in enumerate(rows) if row["action"] == "review"), len(rows))
        rows.insert(first_unknown, {
            "key": "answer", "kind": "new", "label": f"评审补充 · {title}（问题 {context['focus']}）",
            "expected": "", "proposed": proposed, "action": "add", "can_edit_case": False,
            "reason": "将这条答复另列为可回查的场景。采用前确认没有重复覆盖。",
        })
