"""可完整识别的单句约定，供拆句、核对与冲突检查共用。"""
import re

from app.requirement.access_claims import personal_action, role_read, submission_pair
from app.requirement.allocation import allocation, allocation_setting
from app.requirement.analysis_reuse import pure_line
from app.requirement.review_trials import review_policy, review_dimensions
from app.requirement.write_policies import linked_write, write_dimensions, write_policy
from app.requirement.business_controls import allows_return, control, disambiguate, paired_control
from app.requirement.calculation_rules import amount_ratio, share_formula
from app.requirement.checkout_contracts import checkout, checkout_setting, mask_checkout_labels, permitted_wording
from app.requirement.closing_contracts import closing, closing_dimensions, closing_setting
from app.requirement.content_contracts import content_dimensions, content_rule
from app.requirement.decision_conflicts import decision_conflicts
from app.requirement.lifecycle_policies import lifecycle, lifecycle_dimensions, lifecycle_labels, linked_lifecycle
from app.requirement.event_policies import event_policy, event_dimensions, linked_event
from app.requirement.condition_matrix import condition_matrix, matrix_dimensions, pair_status
from app.requirement.decision_terms import holding_limit, integer_range, upload_limit
from app.requirement.decisions import decision
from app.requirement.enumerated_contracts import list_rule
from app.requirement.event_effects import effect_dimensions, event_effect
from app.requirement.field_contracts import field_contract, field_dimensions
from app.requirement.interaction_contracts import interaction, interaction_setting
from app.requirement.organization_claims import organization_dimensions, organization_rule
from app.requirement.effect_claims import required_action
from app.requirement.partial_claims import partial_claim, partial_setting, uncertain_price
from app.requirement.payment_flow import payment_rule, payment_setting
from app.requirement.payment_receipts import receipt_rule, receipt_setting
from app.requirement.permission_tables import matrix
from app.requirement.periodic_contracts import periodic_rule, periodic_setting
from app.requirement.refund_amounts import refund_amount, refund_amount_setting
from app.requirement.refund_authorization import refund_authorization, refund_setting
from app.requirement.room_pools import pool_block
from app.requirement.service_contracts import service_claim, service_setting
from app.requirement.source_scope import mask_quotes
from app.requirement.split_payment import split_payment
from app.requirement.staffing import staffing, staffing_dimensions
from app.requirement.temporal_claims import timed_limit
from app.requirement.text_contracts import text_claim, text_setting


@pure_line
def explicit_contract(text: str) -> bool:
    if field_contract(text) or matrix(text) or content_rule(text) or condition_matrix(text) or lifecycle(text):
        return True
    if pool_block(text) or integer_range(text) or upload_limit(text) or list_rule(text) or periodic_rule(text):
        return True
    if role_read(text) or submission_pair(text) or personal_action(text) or holding_limit(text):
        return True
    if review_policy(text) or control(text) or event_effect(text) or event_policy(text) or timed_limit(text) or write_policy(text):
        return True
    # 能判明取整方向就应参与同一指标的冲突复核。能否起草仍由公式校验单独决定。
    if share_formula(text) or amount_ratio(text):
        return True
    return bool(service_claim(text) or text_claim(text) or interaction(text) or payment_rule(text)
                or receipt_rule(text) or checkout(text) or closing(text) or refund_authorization(text)
                or refund_amount(text) or allocation(text) or split_payment(text) or staffing(text)
                or organization_rule(text) or decision(text)
                or partial_claim(text))


def pending_qualification(first: str, tail: str) -> bool:
    """新识别的单项动作不能脱离紧邻的价格条件或例外，旧版短引文同样复核。"""
    if review_policy(first) and re.match(
            r"^(?:但|不过|仅限|仅对|仅供|仅作|只作参考|除非|例外|只有|不适用|除.{1,30}外)", tail.strip()):
        return True
    if (uncertain_price(first, tail) or paired_control(first, tail) or pair_status(first, tail)
            or linked_event(first, tail) or linked_lifecycle(first, tail) or linked_write(first, tail)):
        return True
    if (tail.strip().startswith(("仅供参考", "只作参考", "仅作示例"))
            and (condition_matrix(first) or control(first) or write_policy(first) or decision(first))):
        return True
    # 独立、完整的导出条件不限制上一项创建、退款或改值操作，省略动作的“只有…”仍须回看前句。
    if tail.strip().startswith("只有") and (export := control(tail)) and export.kind in {"state_export", "report_scope"}:
        if write_policy(first) or ((earlier := control(first)) and earlier.kind not in {"state_export", "report_scope", "omit_field"}):
            return False
    # 如“只有财务可以重新开票”，不能回填成前一句的红票下载也仅限财务。
    if (following := lifecycle(tail)) and following.kind == "issue":
        if (prior := lifecycle(first)) and prior.kind != "issue":
            return False
    return bool(re.match(r"^(?:但(?:是)?|不过|仅限|除非|仅对|只有|例外|另有|除.{1,30}外)", tail.strip())
                and (event_effect(first) or role_read(first) or organization_rule(first)
                     or partial_claim(first) or upload_limit(first)
                     or condition_matrix(first) or event_policy(first) or lifecycle(first) or write_policy(first) or control(first)))


def wording_contract(text: str) -> bool:
    contract = text_claim(text)
    ui = interaction(text)
    receipt = receipt_rule(text)
    return bool((contract and contract.kind == "error") or (ui and ui.kind == "loading")
                or (receipt and receipt.kind == "retry") or permitted_wording(checkout(text)))


def mask_contract_labels(text: str) -> str:
    """只有完整识别的固定提示才屏蔽内部的疑问标记，限定条件仍参与语义检查。"""
    if "“" in text and ((ui := interaction(text)) and ui.kind == "loading"
                       or (service := service_claim(text)) and service.kind in ("limit", "timeout_retry")
                       or (receipt := receipt_rule(text)) and receipt.kind == "poll"):
        return mask_quotes(text)
    if (rule := content_rule(text)) and rule.kind in ("publication_time","republish_time","archived"):
        return text.replace("当前时间","执行时间").replace("仍然可","支持再").replace("仍可","支持")
    return mask_checkout_labels(disambiguate(lifecycle_labels(text)))


def contract_setting(raw: str) -> tuple[str, tuple] | None:
    if trial := review_policy(raw):
        return "核对条件和对象", trial
    if (temporary := control(raw)) and temporary.kind == "suspended":
        period, _, original, subject, _, handback = temporary.parts
        return f"{period}期间已{original}的{subject}能否{handback}", (allows_return(temporary),)
    if item := lifecycle(raw):
        return "权限、版本和显示规则", item
    if policy := event_policy(raw):
        return "业务事件与处理约定", policy
    if item := condition_matrix(raw):
        return "数量、状态与处理分支", item
    if action := personal_action(raw):
        condition = action.condition + "后" if action.condition else ""
        return f"{action.record}{condition}{action.verb}的身份", (action.actor, action.scope, action.allowed)
    if cap := holding_limit(raw):
        return cap.subject, (cap.count,)
    if limit := timed_limit(raw):
        return limit[0], limit[1:]
    if effect := event_effect(raw):
        return "事件处理约定", tuple(effect_dimensions(effect))
    if pair := submission_pair(raw):
        author, leader, _ = pair
        return f"{author.actor}与{leader.actor}{author.verb}{author.record}的范围", pair
    if pair := role_read(raw):
        role, _ = pair
        return f"{role.verb}{role.record}的限定角色", (role.scope, role.actor)
    if ratio := amount_ratio(raw):
        return f"逐件{ratio.category}的金额口径与取整方式", ("实付" in ratio.item, ratio.precision, ratio.rounding)
    if period := periodic_rule(raw):
        return periodic_setting(period)
    if listing := list_rule(raw):
        return listing.setting()
    if bounds := integer_range(raw):
        return f"{bounds.field}的{bounds.action}整数范围", (bounds.low, bounds.high)
    if limit := upload_limit(raw):
        return f"单次{limit.action}{limit.field}的数量上限", (limit.count,)
    if rule := text_claim(raw):
        return text_setting(rule)
    if ui := interaction(raw):
        return interaction_setting(ui)
    if payment := payment_rule(raw):
        return payment_setting(payment)
    if receipt := receipt_rule(raw):
        return receipt_setting(receipt)
    if cash := checkout(raw):
        return checkout_setting(cash)
    if policy := closing(raw):
        return closing_setting(policy)
    if refund := refund_authorization(raw):
        return refund_setting(refund)
    if amount := refund_amount(raw):
        return refund_amount_setting(amount)
    if share := allocation(raw):
        return allocation_setting(share)
    if organization := organization_rule(raw):
        return "组织资料约定", tuple(organization_dimensions(organization))
    if rule := staffing(raw):
        return "编制适用条件", rule
    if branch := decision(raw):
        return "分支的适用条件和处理结果", branch
    if partial := partial_claim(raw):
        return partial_setting(partial)
    return service_setting(raw)


def contract_dimensions(raw: str):
    if positive := required_action(raw):
        yield positive
    if trial := review_policy(raw):
        yield from review_dimensions(trial)
    elif rule := write_policy(raw):
        yield from write_dimensions(rule)
    elif item := lifecycle(raw):
        yield from lifecycle_dimensions(item)
    elif policy := event_policy(raw):
        yield from event_dimensions(policy)
    elif item := condition_matrix(raw):
        yield from matrix_dimensions(item)
    elif table := matrix(raw):
        for cell in table:
            yield f"{cell.role}的{cell.operation}权限", (cell.allow,)
    elif content := content_rule(raw):
        yield from content_dimensions(content)
    elif form := field_contract(raw):
        yield from field_dimensions(form)
    elif effect := event_effect(raw):
        yield from effect_dimensions(effect)
    elif share := share_formula(raw):
        yield "初分摊的取整方式", (share.rounding,)
        if share.symbol and len(share.symbol) == 1:
            yield "分摊使用的总优惠代号", (share.symbol,)
    elif policy := closing(raw):
        yield from closing_dimensions(policy)
    elif rule := staffing(raw):
        yield from staffing_dimensions(rule)
    elif organization := organization_rule(raw):
        yield from organization_dimensions(organization)
    elif (listing := list_rule(raw)) and listing.kind in ("required", "optional"):
        for name in listing.members:
            yield f"{listing.context}的{name}是否必填", (listing.kind,)
    elif submission_pair(raw):
        # 按实际承诺的各项权限比对，主管“可查看”本身不排斥更严格的范围。
        return
    elif decision(raw):
        # 分支按共同适用范围核对，不能只因为处理结果不同就互相否定。
        return
    elif setting := contract_setting(raw):
        yield setting


def contract_conflicts(rows, findings):
    known = {frozenset(f["requirement_ids"]) for f in findings}
    for fields, ids in decision_conflicts((row.id, row.description) for row in rows):
        if frozenset(ids) not in known:
            yield dict(requirement_ids=ids,
                       question=f"同一组「{fields}」输入有相反的处理结果，请核对边界、组合条件和各分支。")
    groups = {}
    for row in rows:
        for key, params in contract_dimensions(row.description):
            groups.setdefault(key, {})[row.id] = params
    for key, group in groups.items():
        if len(set(group.values())) > 1 and frozenset(group) not in known:
            yield dict(requirement_ids=list(group),
                       question=f"「{key}」有不同约定，请确认各自的适用条件和最终取值。")
