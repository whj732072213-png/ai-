"""CI 文件协议。纯标准库，平台与离线 pytest 适配器共用。摘要用于内容核对，不认证执行来源。"""
import hashlib
import json
import re

MAX_SIZE = 128 * 1024
MAX_CASES = 200
MAX_BUILD = 10**12 - 1
MAX_ATTEMPT = 999999
MAX_ID = 2**53 - 1
PLAN = "atp-ci-plan/v1"
RECEIPT = "atp-ci-receipt/v1"
STATUSES = ("passed", "failed", "error", "skipped")


class Invalid(ValueError):
    pass


def _check(ok):
    if not ok:
        raise Invalid("计划或回执的格式、范围与用例版本不一致。")


def _number(value, upper=MAX_ID, minimum=1):
    return type(value) is int and minimum <= value <= upper


def _unique(pairs):
    obj = dict(pairs)
    _check(len(obj) == len(pairs))
    return obj


def parse(raw):
    _check(type(raw) in (str, bytes) and len(raw) <= MAX_SIZE)
    try:
        if isinstance(raw, str):
            _check(len(raw.encode()) <= MAX_SIZE)
        elif isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        obj = json.loads(raw, object_pairs_hook=_unique)
    except (RecursionError, ValueError, UnicodeError):
        raise Invalid("请使用当前计划或对应的 UTF-8 JSON 回执。") from None
    _check(type(obj) is dict)
    return obj


def digest(plan):
    core = {k: v for k, v in plan.items() if k != "digest"}
    value = json.dumps(core, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(value.encode()).hexdigest()


def _reference(obj, fields):
    _check(
        type(obj) is dict and set(obj) == {"schema", "plan_id", "digest", "project_id", "build_id", *fields}
    )
    _check(_number(obj["project_id"]) and _number(obj["build_id"], MAX_BUILD))
    for k, n in (("digest", 64), ("plan_id", 32)):
        _check(type(obj[k]) is str and len(obj[k]) == n and re.fullmatch("[a-f0-9]+", obj[k]))


def _cases(values, *, statuses=False):
    _check(type(values) is list and len(values) <= MAX_CASES)
    seen = set()
    keys = {"id", "version", "status"} if statuses else {"id", "version"}
    for row in values:
        _check(type(row) is dict and set(row) == keys)
        _check(_number(row["id"]) and _number(row["version"]) and row["id"] not in seen)
        seen.add(row["id"])
        if statuses:
            _check(row["status"] in STATUSES)


def validate_plan(plan):
    counts = ("manual_count", "deferred_count", "gap_count")
    _reference(plan, ["cases", "executed", "release_authorized", *counts])
    _check(plan["schema"] == PLAN and plan["executed"] is False and plan["release_authorized"] is False)
    for k in counts:
        _check(_number(plan[k], minimum=0))
    _cases(plan["cases"])
    _check(plan["cases"] and plan["digest"] == digest(plan))
    return plan


def validate_receipt(data, plan=None):
    _reference(data, ["attempt", "results"])
    _check(data["schema"] == RECEIPT and _number(data["attempt"], MAX_ATTEMPT))
    _cases(data["results"], statuses=True)
    if plan is not None:
        _check(all(data[k] == plan[k] for k in ("plan_id", "digest", "project_id", "build_id")))
        versions = {m["id"]: m["version"] for m in plan["cases"]}
        _check(all(versions.get(r["id"]) == r["version"] for r in data["results"]))
    return {**data, "results": sorted(data["results"], key=lambda r: r["id"])}


def summarize(data, plan):
    """每次必须独立覆盖完整范围，禁止将上次通过项并入本次。"""
    data = validate_receipt(data, plan)
    results = {r["id"]: r["status"] for r in data["results"]}
    groups = {key: [] for key in (*STATUSES, "missing")}
    for case in plan["cases"]:
        cid = case["id"]
        groups[results.get(cid, "missing")].append(cid)
    if groups["failed"] or groups["error"]:
        status = "failed"
    elif groups["skipped"] or groups["missing"]:
        status = "incomplete"
    else:
        status = "reported_passed"
    return dict(attempt=data["attempt"], status=status, **{**groups, "passed": len(groups["passed"])})
