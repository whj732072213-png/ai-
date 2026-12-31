"""收银台的字段、单一选择、排序与校验。缺失表格只保留引用名。"""
import re

from app.requirement.application_claims import SMALL_COUNT
from app.requirement.payment_flow import PaymentRule, payment_text
from app.requirement.service_contracts import count

_REASON = r"(?:该支付方式维护中|当前版本不支持|余额不足|交易受限|系统维护中|渠道维护中|额度不足|暂不可用)"
_DISPLAY = r"(?:图标|名称|优惠文案|可用状态|支付方式名称)"
_DETAIL = r"(?:优惠券名称与抵扣金额|平台活动优惠|积分抵扣|余额抵扣|红包抵扣|商家优惠)"
_RULES = {
    "more": re.compile(
        rf"收银台按用户(?:当前|所选)?终端能力展示可用支付方式,同一终端下最多展示({SMALL_COUNT})种方式,"
        r"超出部分收纳至“[^“”]{1,30}”"
    ),
    "default": re.compile(
        rf"默认支付方式置顶:优先取该用户在({SMALL_COUNT})天内最近一次支付成功使用的方式;"
        r"无历史记录时取运营后台为该端配置的默认方式"
    ),
    "ranking": re.compile(
        r"其余方式按(?:运营)?后台配置的权重(降序|升序)排列,权重相同(?:时)?按方式编码(升序|降序)排列"
    ),
    "disabled": re.compile(r"不可用(?:支付)?方式排在可用(?:支付)?方式之后,并置灰不可点击"),
    "fields": re.compile(rf"每种支付方式(?:需|须|必须)展示({_DISPLAY}(?:[、和与及]{_DISPLAY}){{1,4}})"),
    "offer": re.compile(
        r"优惠文案仅在该方式存在可用优惠时展示,(?:格式为“立减([1-9]\d{0,3})元”“满([1-9]\d{0,3})减([1-9]\d{0,3})”等,)?"
        r"同一方式存在多个优惠时展示优惠力度最大的一个"
    ),
    "disabled_reason": re.compile(r"不可用方式的置灰必须同时给出原因文案,禁止只置灰不说明"),
    "reasons": re.compile(rf"原因文案取值限定为:({_REASON}(?:、{_REASON}){{1,7}})"),
    "empty": re.compile(
        r"当全部支付方式均不可用时,收银台展示空态提示“[^“”]{1,100}”,并保留返回订单详情的入口,不得展示空白页面"
    ),
    "cents": re.compile(
        r"(?:全链路)?金额以分为单位进行整数运算,展示层统一转换为元并保留(?:两|2)位小数,千分位使用逗号分隔"
    ),
    "detail": re.compile(rf"优惠明细默认收起,用户点击后展开逐项展示:({_DETAIL}(?:、{_DETAIL}){{1,5}})"),
    "zero": re.compile(
        r"当应付金额为(?:0(?:\.0{1,2})?|零)元时,收银台不展示任何支付方式,直接展示“确认支付”按钮,"
        r"点击后调用零元支付接口完成支付,订单直接置为已支付,支付单记录为支付成功且渠道字段标记为内部结算"
    ),
    "reminder": re.compile(
        rf"剩余时间(少于|小于|不超过)({SMALL_COUNT})秒时,倒计时文字变为提示色并展示“[^“”]{{1,100}}”"
    ),
    "end": re.compile(
        r"倒计时归零后,页面立即置为“订单已关闭”状态,支付按钮不可点击,用户再次操作时提示订单已关闭并引导重新下单"
    ),
    "eligibility": re.compile(
        r"创建(?:支付单)?前必须完成以下校验,任一校验不通过即返回对应错误码,且不生成支付单:"
        r"订单存在且属于当前用户;订单状态为待支付;订单未超过支付超时时间;"
        r"请求金额与订单应付金额一致\(误差为0\);所选支付方式在(表[1-9][0-9]{0,3})判定中为可用"
    ),
    "identifier": re.compile(
        rf"支付单号生成规则为字母([A-Z])加14位时间戳\(yyyyMMddHHmmss\)再加({SMALL_COUNT})位随机数字,全局唯一"
    ),
}
_WORDING = {"fields", "offer", "disabled_reason", "reasons"}


def checkout(raw: str) -> PaymentRule | None:
    if not re.search(r"收银台|支付|方式|优惠|原因文案|金额|倒计时", raw):
        return None
    text = payment_text(raw)
    for kind, pattern in _RULES.items():
        if not (m := pattern.fullmatch(text)):
            continue
        parts = m.groups()
        if kind == "offer" and not parts[0]:
            parts = ()
        if kind in ("fields", "reasons", "detail"):
            parts = tuple(re.split("[、和与及]" if kind == "fields" else "、", parts[0]))
            if len(parts) != len(set(parts)):
                return None
        if kind in ("more", "reminder", "empty", "zero", "end"):
            literal = re.search(r"“([^“”\n\r]{1,100})”", raw)
            if not literal or not literal[1].strip() or literal[1] != literal[1].strip():
                return None
            if kind in ("zero", "end") and re.search(r"\s", literal[1]):
                return None
            parts = (*parts, literal[1])
        return PaymentRule(kind, parts)
    return None


def permitted_wording(rule: PaymentRule | None) -> bool:
    return rule is not None and rule.kind in _WORDING


def mask_checkout_labels(raw: str) -> str:
    # “当前版本不支持”是限定的选项名称。不得借此把“当前版本……”的现状变成要求。
    if not ("当前版本不支持" in raw or "“" in raw) or not (rule := checkout(raw)):
        return raw
    if rule.kind == "reasons":
        return raw.replace("当前版本不支持", "指定版本不支持")
    if rule.kind in ("more", "reminder", "empty"):
        return re.sub("“[^“”]+”", lambda m: "◇" * len(m[0]), raw)
    return raw


def checkout_setting(rule: PaymentRule) -> tuple[str, tuple] | None:
    kind, parts = rule
    if kind == "ranking":
        return "收银台权重和编码的排序方向", parts
    if kind == "more":
        return "收银台支付方式展示数量与更多入口", (count(parts[0]), parts[1])
    if kind == "default":
        return "默认支付方式的历史范围", (count(parts[0]),)
    if kind == "empty":
        return "收银台全部不可用的提示", parts
    if kind == "reasons":
        return "不可用原因文案的可选范围", tuple(sorted(parts))
    if kind == "identifier":
        return "支付单号前缀与随机位数", (parts[0], count(parts[1]))
    if kind == "reminder":
        return "支付倒计时提醒条件与提示", (parts[0] == "不超过", count(parts[1]), parts[2])
    return None
