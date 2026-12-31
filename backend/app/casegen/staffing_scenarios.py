"""按状态清单独立计数，在生效时点和流程提交入口分别取证。"""
from collections.abc import Iterator

from app.casegen.scenario import Example
from app.requirement.staffing import CountLimit, staffing

_SETUP = ("在隔离人事环境使用合成员工和可回放的业务日历。按组织单元、职级和生效期间保存原始清单，"
          "每次从同一初态另建一组，关闭真实审批通知。")


def _dimensions(raw):
    samples = [
        {"组织单元": "甲", "职级": "L1", "编制数": 3, "生效期间": ["2026-04-01", "2026-06-30"]},
        {"组织单元": "甲", "职级": "L2", "编制数": 5, "生效期间": ["2026-04-01", "2026-09-30"]},
        {"组织单元": "乙", "职级": "L1", "编制数": 7, "生效期间": ["2026-05-01", "2026-10-31"]},
    ]
    yield Example(
        "编制配置 · 同组织不同职级与同职级不同组织", "positive", _SETUP, {"编制配置": samples},
        ["依次为甲的 L1、L2 和乙的 L1 设置所列编制数和生效期间，保留三次配置回执。",
         "重新打开编制清单，按组织单元和职级组合定位每项，将数量与起止日期同原始输入逐项比对。"],
        raw, "甲 L1、甲 L2、乙 L1 的编制数依次为 3、5、7，各自生效期间与输入一致，配置不串用。",
    )


def _states(raw, inside, outside):
    together = {label: i + 1 for i, label in enumerate((*inside, *outside))}
    samples = [{label: 1} for label in together]
    if len(together) > 1:
        samples.append(together)
    for counts in samples:
        total = sum(n for label, n in counts.items() if label in inside)
        name = "混合状态" if len(counts) > 1 else next(iter(counts))
        excluded = "、".join(label for label in counts if label in outside)
        reason = f"{excluded}不计入占用。" if excluded else f"{name}计入占用。"
        yield Example(
            f"编制占用 · {name}", "positive" if total else "negative", _SETUP,
            {"状态人数": counts, "应计占用": total},
            ["选取清单为空的同一统计范围，按所列状态和人数建立互不重复的员工，核实各人的实际生效状态。",
             "触发编制占用统计，按员工清单独立计数，再回查占用明细和汇总值，逐人比对计入情况。"],
            raw, f"{reason}本组应计占用为 {total} 人。",
        )


def _effective(raw, excluded, *events):
    for event in events:
        source = {"入职": ["甲"], "离职": ["甲"], "调动": ["甲", "乙"]}[event]
        scope = "跨组织核对" if "调动" in events else "单组织核对"
        yield Example(
            f"{event}生效时更新占用 · {scope}", "state_transition", _SETUP,
            {"变动": event, "员工": "E01", "涉及组织": source, "生效日": "2026-06-10"},
            [f"为 E01 准备会改变占用的{event}记录，核对生效前在{'、'.join(source)}的人员清单与占用数。",
             f"推进到 6 月 10 日的约定生效点，记录{event}实际生效时间，立即回查各涉及组织的占用数与更新时间。",
             "按已核实的计入规则重新清点生效后的人员，与占用明细和汇总比对，记录更新时延。"
             + ("另行核对乙组织的人员与占用数，区分实际调动和无关人员变更。" if "调动" in events else "")],
            raw, f"{event}生效时涉及范围的占用数实时更新，与生效后的独立清点结果一致。",
            "用哪个时间源和最大允许时延判定实时更新？未给定时先保留实测时差。",
        )
    if excluded:
        yield Example(
            f"编制变动 · {excluded}员工与已占用清单", "negative", _SETUP,
            {"原占用": 3, "新增员工状态": excluded, "新增人数": 1},
            [f"保存甲组织当前 3 名占用人员的清单，另加入一名{excluded}员工，不改变既有人员状态。",
             "按生效时点回查新员工状态，再查同一组织的占用明细和人数，按原人员标识排查替换。"],
            raw, f"{excluded}员工不计入占用。原清单保持 3 人。",
        )


def _check(raw, *events):
    samples = [{"组织单元": unit, "职级": grade, "数量": n}
               for unit, grade, n in (("甲", "L1", 0), ("甲", "L2", 3), ("乙", "L1", 5), ("乙", "L2", 7))]
    for event in events:
        for row in samples[:2]:
            grade, count = row["职级"], row["数量"]
            yield Example(
                f"{event}发起 · 甲 {grade} 的编制校验", "boundary" if not count else "positive",
                _SETUP + "开启隔离编制校验跟踪。", {"动作": event, "组织单元": "甲", "职级": grade, "可用编制对照": samples},
                [f"核实四组可用编制与演练数据一致，由甲部门针对 {grade} 发起{event}，记录本次请求标识。",
                 "按请求回查编制校验的组织单元、职级及实际读取数量，对照独立编制清单中同组织和同职级的其他记录。"],
                raw, f"{event}发起时校验甲 {grade} 的可用编制，读取数量为 {count}。",
                "可用编制不足时按什么条件办理？" if not count else "",
            )


def _special(raw, kind, op, literal, process, role="", ledger=""):
    limit = CountLimit(op, int(literal))
    for count in range(limit.value - 1, limit.value + 2):
        active = limit.contains(count)
        data = {"可用编制": count, "流程": process, "申请标识": f"HR-{count-limit.value+2:02d}"}
        start = (f"以演练申请标识关联本轮记录。将{process}对应的可用编制置为 {count}，"
                 f"确认其他提交条件均满足，发起并提交{process}流程。")
        if not active:
            yield Example(
                f"{process}编制 · {count} 的适用范围", "boundary", _SETUP, data,
                [start, "回查提交回执、实际审批路径和处理记录，单独记录本次走向。"],
                raw, question=f"可用编制为 {count} 未命中该条件。"
                + ("是否另需特批，依据什么规则判断办理路径？" if role else "依据什么规则判断可否提交？"),
            )
            continue
        if kind == "blocked":
            yield Example(
                f"{process}编制 · {count} 时禁止提交", "negative", _SETUP, data,
                [start, "记录提交回执，重新查询本次申请的实际状态与提交记录，核对是否已经提交。"],
                raw, f"可用编制为 {count} 时{process}流程不可提交，回查无本次成功提交记录。",
            )
            continue
        if kind == "waived":
            yield Example(
                f"{process}编制 · {count} 时免除指定特批", "permission", _SETUP, data,
                [start, "保留其他已配置审批条件，核对本次申请实际生成的节点和必须通过的审批人。"],
                raw, f"{process}流程可提交，本次不要求{role}特批。",
                f"无需指定特批时，哪些情形仍应在{ledger}留下特批记录？" if ledger else "是否还有其他必要的审批环节？",
            )
            continue
        yield Example(
            f"{process}编制 · {count} 时提交与特批", "boundary", _SETUP, data,
            [start, f"保存提交回执。在{role}尚未处理时按标识回查状态与节点，尝试直接完成该流程，记录实际结果。"],
            raw, f"可用编制为 {count} 时{process}流程可提交，仍需{role}特批，不能跳过特批完成流程。",
        )
        yield Example(
            f"{process}编制 · {count} 时特批留痕", "state_transition", _SETUP, data,
            [start, f"由演练{role}完成特批，另存本次申请和审核记录，按申请标识回查{ledger}，核对记录归属。"],
            raw, f"本次{process}特批记录可在{ledger}中查到，能对应本次申请。",
        )


def staffing_examples(raw: str) -> Iterator[Example]:
    if not (rule := staffing(raw)):
        return
    kind, parts = rule
    if kind == "states":
        yield from _states(raw, *(group.split("、") for group in parts))
    elif kind == "configuration":
        yield from _dimensions(raw)
    elif kind == "check":
        yield from _check(raw, *parts)
    elif kind == "effective":
        yield from _effective(raw, *parts)
    elif kind in ("special", "blocked", "waived"):
        yield from _special(raw, kind, *parts)
