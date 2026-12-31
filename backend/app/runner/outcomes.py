"""Known gaps between an HTTP assertion and a business outcome.

Only fixed reason codes enter execution snapshots. Never copy response values
or paths into the warning. Passing these checks does not authorize a release.
"""
from __future__ import annotations

import re
from collections import Counter

from app.runner.sequence import TEMPLATE

MESSAGES = {
    "IDENTITY_UNVERIFIED": "未证实是同一业务对象，请在同一条记录中核对票号或订单号与业务状态，有提取变量时请引用原值",
    "ID_ONLY": "仅核对了标识，请补充对应记录的业务状态或流水",
    "RECEIPT_ONLY": "仅确认受理或排队，需在同一测试点后续回查业务状态或流水",
    "TOTALS_ONLY": "取消和新建总数不足以证明新旧记录归属，请逐笔核对是否完整、重复或错配",
    "CONTEXT_ONLY": "仅核对了来源、渠道或时间等信息，请补充同一记录的业务状态或流水",
    "NO_OUTCOME": "缺少内容断言，状态码或结构检查不足以确认业务结果",
    "UNKNOWN_OUTCOME": "无法识别本次执行保存的证据标记，请人工核对",
    "CHAIN_TAIL": "顺序业务链的末步缺少可核对的业务结果",
}

_RECEIPTS = {"accepted", "received", "queued", "success", "ok", "submitted", "pending",
             "processing", "in_progress", "in progress", "waiting"}
_RECEIPT_TEXT = _RECEIPTS | {"已受理", "已接收", "已提交", "已入队", "排队中", "处理中", "进行中", "等待中"}
_IDENTITIES = {"id", "ticket", "ticketno", "ticketnumber", "ticketid", "orderno", "ordernumber", "orderid"}
_IDS = {"requestid", "taskid", "jobid", "traceid"} | _IDENTITIES
_CREATED = {"created", "createdcount", "newcount"}
_CANCELLED = {"cancelled", "canceled", "cancelledcount", "canceledcount"}
_CONTEXT = {"source", "region", "channel", "time", "timestamp", "requesttime", "duration", "trace"}


def safe_request_snapshot(snapshot):
    """Do not reproduce an unknown diagnostic code as arbitrary text."""
    if not isinstance(snapshot, dict):
        return {}
    code = snapshot.get("outcome_code")
    if "outcome_code" in snapshot and (not isinstance(code, str) or code not in MESSAGES):
        return {**snapshot, "outcome_code": "UNKNOWN_OUTCOME"}
    return snapshot


def _field(path) -> str:
    return str(path or "").strip().split(".")[-1].casefold().replace("_", "").replace("-", "")


def _record(path: str) -> str:
    # Keep parent keys case-sensitive and preserve every array index.
    return path.strip().removeprefix("$").removeprefix(".").rpartition(".")[0]


def _is_receipt(key, expect):
    text = str(expect).strip().casefold()
    return ((key in _RECEIPTS and text in {"true", "1"} | _RECEIPT_TEXT)
            or (key in {"status", "state", "message", "msg"} and text in _RECEIPT_TEXT)
            or (key == "code" and text in {"0", "200", "202"}))


def _valid_pairs(pairs, count):
    """A one-to-one transfer needs two complete, distinct sets of identifiers."""
    if not count or len(pairs) != count:
        return False
    if any(type(value) not in (str, int) or not str(value).strip() for pair in pairs for value in pair):
        return False
    old = {str(key).strip() for key, _ in pairs}
    new = {str(value).strip() for _, value in pairs}
    return len(old) == len(new) == count and old.isdisjoint(new)


def _quantity(value):
    """Accept integer totals regardless of JSON number vs decimal string representation."""
    if type(value) not in (int, float, str):
        return None
    text = str(value).strip()
    if not re.fullmatch(r"[+-]?[0-9]+(?:[.][0-9]+)?", text):
        return None
    whole, _, fraction = text.partition(".")
    if len(whole) > 20 or fraction.strip("0"):
        return -1
    return int(whole)


def _copies_identifier(key, value):
    # Flat ledgers have no "mappings" namespace. Require an identifiable
    # transformation (the full original ID with a delimited prefix/suffix).
    # Two arbitrary metadata columns are never sufficient.
    if not isinstance(value, str):
        return False
    return any(value.startswith(key + sep) or value.endswith(sep + key) for sep in "-_:/.")


def _mapping_proof(record, count, comparisons):
    groups = []
    keyed = {}
    indexed = {}
    direct = []
    restored = False
    for path, value in comparisons:
        parent = _record(path)
        key = _field(path)
        if parent == record:
            if key in ("mappings", "mapping"):
                if isinstance(value, dict):
                    groups.append(list(value.items()))
                elif isinstance(value, list) and all(isinstance(item, dict) for item in value):
                    groups.append([(item.get("oldId", item.get("old_id")), item.get("newId", item.get("new_id")))
                                   for item in value])
                else:
                    return False
            elif key in {"active", "activecount", "originalsactive", "restored", "restoredcount"}:
                restored |= value is True or (_quantity(value) or 0) > 0
            elif _copies_identifier(path.split(".")[-1], value):
                direct.append((path.split(".")[-1], value))
        elif _record(parent) == record:
            if _field(parent) in ("mappings", "mapping"):
                keyed.setdefault(parent, []).append((path.split(".")[-1], value))
            elif key in {"oldid", "newid"}:
                name, sep, suffix = parent.rpartition("[")
                if sep and _field(name) in ("mappings", "mapping") and suffix.endswith("]"):
                    index = suffix[:-1]
                    if not index.isdecimal() or len(index) > 10:
                        return False
                    row = indexed.setdefault(name, {}).setdefault(int(index), {})
                    if key in row:
                        return False
                    row[key] = value
    groups.extend(keyed.values())
    for rows in indexed.values():
        if sorted(rows) != list(range(len(rows))):
            return False
        groups.append([(row.get("oldid"), row.get("newid")) for row in rows.values()])
    if count == 0:
        return restored and not direct and not any(groups)
    return all(_valid_pairs(pairs, count) for pairs in (groups or [direct]))


def _batch_outcome(totals, comparisons):
    # Neither an acknowledgement nor an overall status proves ownership.
    if len({key for counts in totals.values() for key in counts}) < 2:
        return True
    for record, counts in totals.items():
        count = counts.get("created")
        if count is None or count != counts.get("cancelled") or count < 0:
            return False
        if not _mapping_proof(record, count, comparisons):
            return False
    return True


def outcome_code(assertions) -> str:
    """Recognize weak checks from the declared assertions, without using titles."""
    receipt = has_id = contains_text = False
    identities = set()
    observations = set()
    totals = {}
    comparisons = []
    for item in assertions or []:
        if not isinstance(item, dict) or "expect" not in item:
            continue
        expect = item["expect"]
        if item.get("type") == "contains" and str(expect).strip():
            if str(expect).strip().casefold() in _RECEIPT_TEXT:
                receipt = True
            else:
                contains_text = True
            continue
        path = item.get("path")
        if item.get("type") != "jsonpath" or not isinstance(path, str) or not path.strip():
            continue
        key, record = _field(path), _record(path)
        if _is_receipt(key, expect):
            receipt = True
        elif key in _IDS:
            has_id = True
            if key in _IDENTITIES:
                identities.add(record)
        elif key in _CREATED | _CANCELLED and (count := _quantity(expect)) is not None:
            counts = totals.setdefault(record, {})
            counts["created" if key in _CREATED else "cancelled"] = count
        else:
            comparisons.append((path, expect))
            if key not in _CONTEXT:
                observations.add(record)
    if totals and not _batch_outcome(totals, comparisons):
        return "TOTALS_ONLY"
    if identities and comparisons and not identities.issubset(observations):
        return "IDENTITY_UNVERIFIED"
    if observations or totals or (contains_text and not has_id and not receipt):
        return ""
    if receipt:
        return "RECEIPT_ONLY"
    if comparisons and not has_id:
        return "CONTEXT_ONLY"
    return "ID_ONLY" if has_id else "NO_OUTCOME"


def _identity_gaps(cases, codes):
    """The variable must still refer to the original extraction when the
    result is checked. An echo on its own does not verify a state change.
    """
    pending = {}
    unresolved = set()
    for step, (case, code) in enumerate(zip(cases, codes)):
        scope = (case.project_id, case.requirement_id, case.test_point_id)
        request = case.request if isinstance(case.request, dict) else {}
        for row in request.get("variables") or []:
            if isinstance(row, dict) and isinstance(row.get("name"), str):
                pending.pop(row["name"], None)
        if not code and pending:
            comparisons = [a for a in case.assertions or [] if isinstance(a, dict)
                           and a.get("type") == "jsonpath" and "expect" in a]
            # outcome_code has already checked that each identity has an
            # observation in its own record, even for indexed collections.
            for assertion in comparisons:
                ref = TEMPLATE.fullmatch(str(assertion["expect"]))
                if ref and ref[1] in pending:
                    origin = pending[ref[1]]
                    if origin[0] == scope and origin[1] == _field(assertion.get("path")):
                        unresolved.discard(origin)
        for row in request.get("extract") or []:
            if not isinstance(row, dict) or not isinstance(row.get("name"), str):
                continue
            name, key = row["name"], _field(row.get("path"))
            pending.pop(name, None)
            if (code == "RECEIPT_ONLY" and row.get("required", True)
                    and row.get("source", "json") == "json" and key in _IDENTITIES):
                # One case can run twice. Reassigning a variable cannot verify
                # the first issue operation retrospectively.
                pending[name] = (scope, key, name, step)
                unresolved.add(pending[name])
    return {entry[0] for entry in unresolved}


def outcome_gaps(cases, *, sequence: bool) -> dict[int, str]:
    """An acknowledgement may precede a strong check of that same point.
    Independent checks, another point, an earlier read or a different run do
    not establish the effect of the action.
    """
    gaps = {}
    confirmed = set()
    codes = [outcome_code(case.assertions) for case in cases]
    unbound = _identity_gaps(cases, codes) if sequence else set()
    for case, code in zip(reversed(cases), reversed(codes)):
        scope = (case.project_id, case.requirement_id, case.test_point_id)
        if scope in unbound:
            gaps[case.id] = "IDENTITY_UNVERIFIED"
        elif not code:
            if case.test_point_id is not None:
                confirmed.add(scope)
        elif not (sequence and code == "RECEIPT_ONLY" and scope in confirmed):
            gaps[case.id] = code
    if sequence and cases and cases[-1].id in gaps:
        for case in cases:
            gaps.setdefault(case.id, "CHAIN_TAIL")
    return gaps


def completed_record_problem(run, rows) -> str:
    """Validate an entire frozen run, never a page, filter or today's editable cases."""
    if run.status != "completed" or (not run.total and not rows and not run.case_ids):
        return ""
    actual_ids = [row.case_id for row in rows]
    planned_ids = run.case_ids or []
    matching_members = (actual_ids == planned_ids if run.execution_mode == "sequence"
                        else Counter(actual_ids) == Counter(planned_ids))
    if (run.error_code or (run.return_code is not None and run.return_code != int(run.failed > 0))
            or not run.started_at or not run.finished_at or run.finished_at < run.started_at
            or not matching_members or len(rows) != run.total or run.total != run.passed + run.failed
            or run.passed != sum(r.status == "passed" for r in rows)
            or any(r.status not in ("passed", "failed", "error") for r in rows)):
        return "执行结束记录与计划或结果不一致，请核对执行明细"
    if any(r.status == "passed" and (type(r.http_code) is not int or not 100 <= r.http_code <= 599)
           for r in rows):
        return "通过步骤缺少有效的 HTTP 响应记录，请核对执行明细"
    return ""
