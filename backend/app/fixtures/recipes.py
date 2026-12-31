"""从准备单规则挑选模板。证据不足时交给人选，不能用示例、旧要求或标题替代。"""
import re
from app.requirement import preparation_checks as signals
from app.requirement.preparation import _EXAMPLE, _mask
from app.fixtures.recipe import LABELS, VERSION
from app.fixtures.samples import BASIC
from app.fixtures.party import PARTIES, partial_recipe
from app.fixtures.order_scenarios import ORDERS

CATALOG = {**BASIC, **ORDERS, **PARTIES}


_DENY = r"(?:不支持|禁止|不得|不允许|不能|不可|无权)"
_DEALER_REFUND = re.compile(
    rf"(?:经销商{_DENY}|{_DENY}经销商)(?:主动|自行)?(?:办理|发起|提交|申请)?(?:尾款)?退款(?:申请)?$"
)


def _dealer_blocked(line: str) -> bool:
    """只用同一动作的主语和限制，不把其他人的限制或禁止重复申请当成首次也受阻。"""
    for clause in re.split(r"[,，;；。]", re.sub(r"\s+", "", line)):
        match = _DEALER_REFUND.search(clause)
        if match and "尾款" in clause and not re.search(r"非|不再|取消|解除|放开|不限制|无需|不得|平台|直客", clause[:match.start()]):
            return True
    return False


def fixed_capacity_fits(text: str) -> bool:
    """模板使用固定总量。原文已限定数量或比例时，不自行替换成示例数值。"""
    value = r"(?:\d{1,12}|[零〇一二三四五六七八九十百千万两]{1,12})"
    text = _EXAMPLE.sub("", re.sub(r"\s+", "", text))
    return not re.search(
        rf"{value}(?:间|张|份|套|成|[%％]|分之)|一半|半数|"
        rf"(?:物理(?:房量|容量)|房量|容量|配额|总量|上限)(?:为|是|共|有|固定|按|等于|[:：=]|[「“]){{0,4}}{value}",
        text,
    )


def _scenario(raw: str, line: str):
    if re.search("只(?:展示|显示|查询|查看)|仅(?:展示|显示|查询|查看)|不涉及|不调整|不变更|规则不变", line):
        return None
    if (
        "待审批" in raw
        and "审批" in raw
        and re.search("状态|申请单", line)
        and re.search("仅|只", line)
        and re.search("显示|展示", line)
        and "按钮" in line
        and not signals.restricted(line)
    ):
        return "approval"
    if (
        "游客" in line
        and re.search("记录.{0,3}核销时间", line)
        and re.search("经办人|操作人", line)
        and not signals.restricted(line)
    ):
        return "attendance"
    if signals.display_only(line):
        return None
    if _dealer_blocked(line):
        return "refund_rights"
    if ("价格" in line and re.search(r"(?<![\d.十百])(?:4|四)\s*位小数", line)
            and re.search(r"(?:填|输入|为|等于)\s*0(?![\d.]).{0,10}(?:免|不收)", line)):
        return "precision"
    if signals.restricted(line):
        return None
    if re.search("分销商|经销商", line) and "带入" in line and "授信" in line and re.search("签约价|价格|定价", line):
        return "distributor"
    if "定金" in line:
        if re.search("逾期|超时", line) and "违约金" in line:
            return "overdue"
        if "航次" in line and re.search("合计|汇总|总额", line):
            return "aggregate"
    if re.search("改房型|换房|升舱", line) and "库存" in line and re.search("调换|对调|互换", line):
        return "swap"
    return None


def recommend(rules: list[str], *, source: str = "") -> str | None:
    """单句同时命中所需词才推荐。模板提供可选初态，不推断业务结论。"""
    candidates = []
    for rule in rules:
        raw = _EXAMPLE.sub("◇", rule)
        line = _mask(raw)
        if signals.excluded(line):
            continue
        if key := _scenario(raw, line):
            return key
        if not re.search("只(?:展示|显示|查询|查看)|仅(?:展示|显示|查询|查看)", line):
            candidates.append((line, rule))
    lines = [line for line, _ in candidates]
    parts = signals.active_parts(lines)
    if signals.exchange(lines):
        return "ticket"
    if signals.price_difference(lines):
        return "rebook"
    for line, rule in candidates:
        if "入职日期" in line and "确认日期" in line:
            return "onboard"
        if "开航" in line and "未取消" in line and "订单" in line:
            return "guest"
        if signals.display_only(line) or signals.restricted(line):
            continue
        if re.search("批量|批转", line) and re.search("转.+订单|换单|生成新单", line):
            return "transfer"
        if "释放" in line and re.search("退订|退票|取消申请|退款", line):
            return partial_recipe(_mask(rule), _mask(source or "。".join(rules)))
    if any(
        re.search("合计|总和|之和|超配|配额", line)
        and re.search("库存池|物理房量|总量|配额", line)
        and not signals.display_only(line) and not signals.name_length_limit(line) and not signals.retry_blocked(line)
        for line in lines
    ):
        return "capacity" if fixed_capacity_fits(source or "。".join(rules)) else None
    if any("同步" in part and re.search("每小时|手动|实名", part) for part in signals.sync_actions(parts)):
        return "sync"
    if signals.compare_payments(parts) or any(
        not signals.restricted(part) and re.search("付全款|全款支付|(?:支付|补缴|补交|补付|缴纳|交|付)(?:定金|尾款)|发起尾款退款", part)
        for part in parts
    ):
        return "payment"
    return None
