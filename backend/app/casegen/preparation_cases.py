"""普通粘贴的本地用例设计。步骤与数值是演练建议，预期只取当前规则的完整引文。"""
import re
from collections.abc import Iterator

from app.casegen.access_scenarios import access_examples
from app.casegen.review_scenarios import review_examples
from app.casegen.write_scenarios import write_examples
from app.casegen.allocation_scenarios import allocation_examples
from app.casegen.application_scenarios import application_examples, paired_examples
from app.casegen.boundary_scenarios import boundary_examples
from app.casegen.calculation_scenarios import calculation_examples
from app.casegen.checkout_scenarios import checkout_examples
from app.casegen.closing_scenarios import closing_examples
from app.casegen.decision_scenarios import decision_examples
from app.casegen.enumerated_scenarios import list_examples
from app.casegen.event_scenarios import event_examples
from app.casegen.content_scenarios import content_examples
from app.casegen.field_scenarios import field_examples
from app.casegen.permission_scenarios import permission_examples
from app.casegen.form_scenarios import form_examples
from app.casegen.interaction_scenarios import interaction_examples
from app.casegen.organization_scenarios import organization_examples
from app.casegen.effect_scenarios import effect_examples
from app.casegen.partial_scenarios import partial_examples
from app.casegen.payment_flow_scenarios import payment_flow_examples
from app.casegen.payment_scenarios import payment_examples
from app.casegen.periodic_scenarios import periodic_examples
from app.casegen.profile_scenarios import profile_examples
from app.casegen.receipt_scenarios import receipt_examples
from app.casegen.record_scenarios import record_examples
from app.casegen.refund_amount_scenarios import refund_amount_examples
from app.casegen.refund_authorization_scenarios import refund_authorization_examples
from app.casegen.split_payment_scenarios import split_payment_examples
from app.casegen.staffing_scenarios import staffing_examples
from app.casegen.relation_scenarios import relation_examples
from app.casegen.result_scenarios import result_examples
from app.casegen.scenario import Example, ScenarioPlan
from app.casegen.business_event_scenarios import business_event_examples
from app.casegen.lifecycle_scenarios import lifecycle_examples
from app.casegen.condition_scenarios import condition_examples
from app.casegen.control_scenarios import control_examples
from app.casegen.service_scenarios import service_examples
from app.casegen.temporal_scenarios import paired_window_examples, temporal_examples
from app.casegen.text_scenarios import text_examples
from app.casegen.transaction_scenarios import transaction_examples
from app.casegen.validation_scenarios import validation_examples
from app.casegen.workflow_scenarios import workflow_examples
from app.requirement import related_checks
from app.fixtures.recipes import CATALOG, fixed_capacity_fits, recommend
from app.requirement.preparation import _mask, preview_text
from app.requirement.review_guides import guide_for
from app.requirement.calculation_rules import unclear_calculation
from app.requirement.independent_clauses import conflicting_settings, independent_parts, semicolon_spans, shared_scope
from app.requirement.semantic_review import needs_clarification
from app.requirement.preparation_checks import QUOTA_WRITE, amount_review, quota_retry
from app.requirement.preparation_examples import retained_inventory, sale_toggle
from app.requirement.room_pools import PoolBlock, pool_block


def _inventory(quote: str, capacity: bool, block: PoolBlock | None = None) -> Iterator[Example]:
    text = _mask(quote)
    sample = CATALOG["capacity"].initial
    total, first, second = sample[0]["limit"], sample[1]["used"], sample[2]["used"]
    setup = f"在隔离环境准备同一房型，物理房量 {total} 间。保留各池原值，另设不同房型作对照。"
    if block:
        setup = (f"隔离演练。选同一航次、同一房型，物理房量 {total} 间。除甲、乙两池外，其余池为零。"
                 "选未被占用的房间，排除无关写入。另存同航次其他房型、另一航次同房型的快照。")
    if capacity:
        for delta, label in [(-1, "少一间"), (0, "恰好达到上限"), (1, "超出一间")]:
            target = total + delta
            if block:
                value = target - first
                # 低于上限的一组也要真正触发写入，不能让未修改的乙池绕过校验。
                before = second if value != second else second - 1
                steps = [
                    f"核实甲池 {first} 间、乙池 {before} 间。只改乙池为 {value} 间。按本航次、本房型复算 {first} + {value} = {target} 间，提交保存。",
                    "记录提示和返回结果。在另一窗口重开配置，按池比对已保存的配额与原值，核对其他房型和另一航次的配额未被计入。",
                ]
                if delta > 0:
                    warning = "应提示超配，" if block.warning else ""
                    outcome = f"首次合计 {target} 间超过物理房量 {total} 间，{warning}不得保存这组配额。重开应保留两池原值。"
                    steps.append(f"检查{'超配提示和' if block.warning else ''}拒绝结果，回读甲池 {first} 间、乙池 {before} 间，排查部分写入。")
                    if block.retry:
                        steps.append(f"在原窗口只调低乙池至 {total-first} 间，合计 {total} 间。再次保存，重开核对两池实存值和提示。")
                        outcome += f"调减至 {total} 间后不再超出本条上限，其他限制单独核实。"
                else:
                    outcome = f"合计 {target} 间未超过物理房量 {total} 间，不应因本条上限阻断。其他限制单独核实。"
                yield Example(f"同房型合计 {target} 间，{label}", "boundary", setup,
                              {"物理房量": total, "甲池": first, "乙池原值": before, "乙池": value, "合计": target},
                              steps, quote, outcome)
                continue
            steps = [
                f"甲池保持 {first} 间，乙池设为 {target-first} 间，其余池为零。单池均未超限，尝试保存。",
                "重开该房型，独立合计全部库存池，另查对照房型与操作前快照。",
            ]
            if delta > 0:
                steps.append(f"核对合计 {target} 间没有成为有效库存，回查各池原值及是否留下部分写入。")
                if retry := quota_retry(text):
                    steps.append(retry)
            else:
                steps.append(f"合计 {target} 间符合本条上限。核对保存结果和剩余 {total-target} 间，另记其他限制。")
            outcome = (f"合计 {target} 间超过物理房量 {total} 间，不得作为有效投放。"
                       if delta > 0 else f"合计 {target} 间未超过物理房量 {total} 间，不触发这条上限。")
            yield Example(f"同房型合计 {target} 间，{label}", "boundary", setup,
                          {"物理房量": total, "甲池": first, "乙池": target-first, "合计": target}, steps,
                          quote, outcome)
        race = Example(
            "两个窗口并发争用最后一间房", "idempotency", setup,
            {"物理房量": total, "甲池初值": first, "乙池初值": second, "各自追加": 1},
            [f"设置甲池 {first} 间、乙池 {second} 间。两窗口读取同一份快照。",
             "窗口一只给甲池加一，窗口二只给乙池加一，同时提交并分别记录返回。",
             f"在第三处重开，按最新合计核对未超出 {total} 间。比对两次回执与实际落库，记录冲突处理及是否静默覆盖。"],
            quote, f"并发提交后，同一房型在全部池的有效投放合计不得超过 {total} 间。冲突处理方式另记。",
        )
        if block:
            race = race._replace(
                steps=[*race.steps[:2], "另开窗口回读实际配额，独立加总。逐笔对照回执、版本和已保存值，记录冲突处理及是否静默覆盖。"],
                outcome="", question=QUOTA_WRITE,
            )
        yield race
    if retained_inventory(text):
        yield Example(
            "未分配进池的剩余房量归属", "positive", setup,
            {"物理房量": total, "甲池": first, "乙池": second, "剩余": total-first-second},
            [f"给甲池与乙池分别投放 {first}、{second} 间，保存后重开并独立加总。",
             "从船方侧回查未分配的剩余房量，与分配明细逐项核对，检查有无跨池重复分配。",
             "减少一个池的一间配额，重新核对船方保留量及其他房型。"],
            quote, f"首次剩余 {total-first-second} 间，减少一间投放后剩余 {total-first-second+1} 间，默认均由船方保留。",
        )


def _daily_limit(quote: str) -> Iterator[Example]:
    """Keep the counting rule tied to one person, one day and the exact withdrawal policy."""
    match = re.fullmatch(
        r"同一(?:名)?员工(?:同一天|每天|每日)(?:只能|只允许)提交(?:一|1)次([\u4e00-\u9fff]{0,8}申请)"
        r"(?:[。，,；;](?:已)?撤回的申请(不占用?|不计入|计入|仍计入|仍占用?)次数)?", re.sub(r"\s+", "", quote)
    )
    if not match:
        return
    subject, policy = match.groups()
    setup = f"在隔离环境准备员工甲和员工乙，确认当天都没有{subject}。使用同一业务时区。"
    yield Example(
        subject+"同日重复提交", "idempotency", setup, {"员工":"甲", "提交次数":2},
        [f"员工甲提交一份{subject}，记录申请编号和当日次数。",
         "保持第一份有效，在另一个窗口第二次提交。独立回查两次提交记录，核对是否多出一份有效申请。"],
        quote, f"同一员工同日最多一份{subject}占用次数，重复提交不得增加有效申请。",
    )
    if policy:
        effect = "不再占用" if policy.startswith("不") else "仍占用"
        yield Example(
            subject+"撤回后再提交", "state_transition", setup,
            {"员工":"甲", "状态":"已撤回", "计数依据":policy+"次数"},
            ["提交申请后记下编号，撤回并重新打开，确认状态确实变成已撤回。",
             "同日再次提交，回查两条记录和次数，核对原申请"+effect+"当日次数。分别记录其他限制的影响。"],
            quote, f"撤回记录{effect}当日次数。再提交时按此计数核对同日限制，其他限制另记。",
        )
    yield Example(
        subject+"换人和跨日对照", "boundary", setup,
        {"员工":["甲","乙"], "日期":["当天","次日"]},
        ["当天先由员工甲提交。保持日期不变，换员工乙单独提交，回查两人的申请和计数。",
         "换回员工甲，在次日用独立数据提交。核对计数是否误用了前一天或他人的申请。"],
        quote, "员工甲当天的记录不占用员工乙的次数，也不占用员工甲次日的次数。",
    )


def _capacity_race(quote: str) -> Iterator[Example]:
    line = re.sub(r"\s+", "", quote)
    if re.fullmatch(r"同一(?:场次|活动|时段|批次)(?:只剩|仅剩)(?:1|一)个名额时[，,]?(?:两|2)人同时提交[，,]?(?:最多|至多)(?:1|一)人成功", line):
        yield Example(
            "两人同时提交争用最后一个名额", "idempotency",
            "在隔离环境给同一对象保留一个名额，准备两名满足条件的申请人和两个独立窗口。",
            {"可用名额":1, "模拟申请人":["甲","乙"]},
            ["记录初始名额，甲乙使用不同申请编号，同时提交并分别保存结果。",
             "独立回查成功记录与剩余名额，按申请编号去重，核对成功人数不超过一人。两人都失败时另查原因。"],
            quote, "只剩一个名额时，按两份独立申请回查，至多一人成功。两人均失败的原因需另查。",
        )
    if re.fullmatch(r"(?:失败者|(?:提交|申请|报名)失败(?:时|后)?)(?:不得|不能|不允许)扣款", line):
        yield Example(
            "失败后核对扣款记录", "recovery", "在隔离环境使用模拟支付，保留提交前的账户余额和流水。",
            {"结果":"失败","核对":"模拟支付流水"},
            ["构造一次失败提交，记录业务编号、失败结果和回执时间。",
             "按业务编号回查模拟账本和余额，核对有无扣款，区分未扣款和扣款后冲正。"],
            quote, "本次失败的提交不得扣款。先扣后冲的情况须单列原始流水，不能只看最终余额。",
        )
    if re.fullmatch(r"取消成功后(?:应|须|必须|自动|应当)?释放名额", line):
        yield Example(
            "取消成功后回查可用名额", "recovery", "准备一条已占用名额的记录，隔离其他操作。",
            {"动作":"取消","检查":"占用记录与剩余名额"},
            ["记录取消前的剩余名额和占用关系，取消并确认业务结果成功。",
             "独立回查占用记录和剩余名额，核对释放量与原占用一致。记录生效时间，不猜测时限。"],
            quote, "取消成功后，原占用的名额应释放，释放量与取消的占用量一致。",
        )


def _specific(quote: str, source: str) -> Iterator[Example]:
    yield from _daily_limit(quote)
    yield from _capacity_race(quote)
    key = recommend([quote], source=source)
    if "房型" in quote or "房量" in quote:
        # 有实际上限时才给出超限断言，不从“修改配额”推定上限。
        line = _mask(quote)
        limit = re.search(
            r"(?:合计|总和|之和)(?:不得|不|不可|不能)超过(?:该房型的)?物理(?:房量|容量)(?:[，；。、,;）)]|$)", line
        )
        # 船方余量可能是单独的第二句。保留既有案例标识，但不用它推断第一句的上限。
        if key == "capacity" or (retained_inventory(line) and fixed_capacity_fits(source or quote)):
            block = pool_block(quote) if key == "capacity" else None
            yield from _inventory(quote, bool(block or (key == "capacity" and limit)), block)
        if sale_toggle(quote, line):
            yield Example(
                "开放销售与配额的实时生效范围", "state_transition",
                "保留甲乙房型的配额、可售量和开关初态，准备可立即回查的销售页。",
                {"房型": ["甲", "乙"], "操作": ["关闭", "恢复", "仅改配额"]},
                ["只关闭甲房型的开放销售并保存。立即重开销售端核对实时变化和未修改配额。",
                 "恢复开关再只改配额，分别检查开关、可售量和其他房型的实际值。"],
                quote, "保存后开放销售状态与配额实时生效。按本次改动回查，记录实际生效时间。",
            )
    if key == "precision":
        for name, values, check, outcome in [
            ("零价与未填分别试算", ["0", "未填"], "独立核对费用明细，确认零价未收费。空值的处理单独记录。",
             "明确填 0 时不收该项费用。未填时不套用零价结论。"),
            ("四位与五位小数的保存精度", ["1.2345", "1.23456"],
             "比较录入、回读与实际计价，核对四位精度。多一位时记录系统处理，拒绝和舍入策略需另行确认。",
             "四位小数样本 1.2345 回读应保留四位精度，第五位的处理方式另行核对。"),
        ]:
            yield Example(name, "boundary", "固定票种、航段与乘客数量，保留原价和试算明细。", {"输入": values},
                          ["依次输入 " + "、".join(values) + "，分别尝试保存并重开。", check], quote, outcome)
    if key == "approval" and all(s in quote for s in ("已通过", "已驳回")):
        yield Example(
            "审批入口随申请状态变化", "state_transition",
            "同一审批账号打开待审批、已通过、已驳回三条脱敏申请，保留待审批旧页。",
            {"状态对照": [row["state"] for row in CATALOG[key].initial[:3]]},
            ["依次打开三张单据，核对待审批时的操作列及已通过、已驳回单据的详情权限。",
             "在另一窗口模拟处理完成，再回到旧页，刷新后核对入口与当前状态，独立检查没有产生第二次审批。"],
            quote, "只有待审批状态显示审批按钮。已通过、已驳回时不显示该按钮，旧页刷新后按最新状态核对。",
        )


def display_title(title: str, quote: str) -> str:
    """直接带入完整的金额条件，避免补写未给出的反向分支或截掉审批人。"""
    generic = title.startswith("边界对照 · ") or title == "切换对象，再回到首次操作的记录"
    if title == "按原对象逐笔核对占用与释放":
        if re.search("换房|升舱|改房型", quote):
            return "换房前后核对占用与释放"
        if "退票" in quote:
            return "退票后逐笔核对占用与释放"
    if (amount_review(quote) or generic) and len(title) + len(quote) + 3 <= 160:
        return f"{title} · {quote}"
    return title


def _actions(quote: str) -> Iterator[str]:
    body = quote[:-1].rstrip() if quote.endswith(("；", ";")) else quote
    if body != quote and "；" not in body and ";" not in body:
        yield body
    else:
        yield from (s.quote for s in independent_parts(body) or semicolon_spans(body))


def _scenarios(raw: str) -> list[Example]:
    for factory in (write_examples, condition_examples, business_event_examples, lifecycle_examples, control_examples,
                    effect_examples, list_examples, interaction_examples, service_examples, text_examples,
                    checkout_examples, receipt_examples,
                    payment_flow_examples, closing_examples, refund_authorization_examples, refund_amount_examples,
                    allocation_examples, split_payment_examples, organization_examples, staffing_examples, periodic_examples,
                    calculation_examples, decision_examples,
                    partial_examples,
                    validation_examples, workflow_examples, form_examples,
                    event_examples, boundary_examples,
                    relation_examples, transaction_examples, application_examples, access_examples, temporal_examples,
                    result_examples, record_examples, payment_examples, profile_examples, review_examples):
        if items := list(factory(raw)):
            return items
    return []


def _single_plan(quote: str, source: str = "") -> ScenarioPlan:
    """只把有专用输入和回查步骤的场景计入覆盖。判定仍绑定完整原句。"""
    if needs_clarification(quote) or unclear_calculation(quote):
        return ScenarioPlan([], [quote])
    if content := list(content_examples(quote, source)):
        return ScenarioPlan(content, [])
    if fields := list(field_examples(quote, source)):
        return ScenarioPlan(fields, [])
    if cells := list(permission_examples(quote, source)):
        return ScenarioPlan(cells, [])
    if pairs := list(paired_examples(quote, source)):
        return ScenarioPlan(pairs, [])
    if windows := list(paired_window_examples(quote, source)):
        return ScenarioPlan(windows, [])
    if items := _scenarios(quote):
        return ScenarioPlan(items, [])
    if shared_scope(quote) or conflicting_settings(quote):
        return ScenarioPlan([], [quote])
    # 保留括号和引号里的分号。领起整段的限制不能被误切成某一项操作。
    examples = []
    gaps = []
    if not re.search(
        r"^(?:若|如[果需]|仅当|只有|当.+时|在.+情况下|除非|针对|对于|仅限)|除外|不受此限制|否则|例外|文案|"
        r"[；;]\s*(?:仅限|仅供|只适用于|仅适用|示例|例如|不适用于|除非|但不含)|"
        r"(?:禁止|不支持|不允许|不得|不做|展示|示例).{0,18}[：:]", _mask(quote)
    ):
        for part in _actions(quote):
            if part == quote:
                break
            matches = _scenarios(part)
            if not matches:
                gaps.append(part)
            examples.extend(matches)
    if examples:
        return ScenarioPlan(examples, gaps)
    explicit = list(_specific(quote, source))
    return ScenarioPlan(explicit, [] if explicit else [quote])


def structured_plan(quote: str, source: str = "", *, joint=None) -> ScenarioPlan:
    """跨句对照不代替单条约束。生成、覆盖统计和核验单使用同一份步骤和开放问题。"""
    plan = _single_plan(quote, source)
    if joint is None:
        joint = (related_checks.for_source(source) or ()) if related_checks.topics(quote) else ()
    for check, anchor in joint:
        if anchor == quote:
            plan.items.append(Example(
                check.title, check.kind, check.setup, {"核对对象": quote, "待确认": check.question},
                list(check.steps), basis=quote, question=check.question,
            ))
    return plan


def designs(quote: str, name: str, *, source: str = "", joint=None) -> list[dict]:
    """不读取准备单内已改写的场景、评审答复和历史执行结果。"""
    plan = structured_plan(quote, source, joint=joint)
    return designs_from_plan(quote, name, plan)


def designs_from_plan(quote: str, name: str, plan: ScenarioPlan) -> list[dict]:
    """已核对的同一原句沿用同一计划。通用场景仍需按当前规则名构造输入。"""
    examples = []
    if plan.unmapped == [quote]:
        sheet = preview_text(quote, False)["sheet"]
        # 单句预览缺少整份原文的其他对象。联动只能由上方完整计划生成一次，不能降为普通正向用例。
        joint_titles = {check.title for check in related_checks.CHECKS}
        fallback = [s for s in sheet["scenarios"] if s["label"] not in joint_titles]
        specific = [s for s in fallback if not s["label"].startswith("核对 · ")
                    and s["label"] != "切换对象，再回到首次操作的记录"]
        # 独立起草从已核实的原文重取方法，不信任预览数据或准备单改写。保留专用场景。
        guide = guide_for(quote)
        if guide and fallback and all(s["label"] == "重开页面，切换有值和空值的记录" for s in specific):
            examples.append(Example(
                "待补充判定 · " + quote, "positive", sheet["preparation"],
                {"核对对象": name, "对照样本": guide.sample, "清理与回查": sheet["cleanup"]},
                list(guide.steps), basis=quote, question=guide.question,
            ))
        else:
            examples.extend(Example(
                row["label"], "positive", sheet["preparation"],
                {"核对对象": name, "清理与回查": sheet["cleanup"]},
                ["在隔离环境按原文限定条件操作，保留对照记录。", row["expected"]],
            ) for row in (specific or fallback))
    return [item.case(quote, name) for item in [*examples, *plan.items]]
