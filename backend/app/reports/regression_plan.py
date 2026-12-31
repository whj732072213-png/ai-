"""对已有影响候选作保守分组。只返回选择理由和本地编号，不授予执行或发布权限。"""
import re

from app.core.conflict import obj_has_unresolved
from app.core.fingerprint import build
from app.models import ApiSpec, Document, Requirement, TestCase, TestPoint
from app.reports.evidence import has_content_check
from app.runner.input_contract import requires_write

FOCUS = {
    "boundary": r"\d|每小时|每日|当日|次日|跨日|跨天|当月|次月|月底|零点|日期|超时|时限|截止|不低于|不超过|分钟",
    "access": "授权|角色|权限|经销商|管理员|访客|租户|本人|登录|直属经理|所属部门",
    "repeat": "重复|重试|幂等|再次|多次|重放|重入",
    "money": "退款|定金|尾款|补差|支付|金额|扣款|工资|计费",
    "capacity": "库存|房型|配额|超配|占用|库存池|升舱|换房|余量|房量|超限|物理容量",
    "approval": "审批|驳回|审批单|待审|复核入口",
    "state": "转换|同步|状态|核销|回执|撤销|离职|入职|生效|作废",
}


def focus_codes(text):
    return [code for code, pattern in FOCUS.items() if re.search(pattern, text)]


def _inputs(record, ignored=()):
    # 既不使用仅按标题的指纹，也不只比较断言类型。新增测试字段默认参与，避免漏判。
    return build({c.name: getattr(record, c.key) for c in record.__table__.columns if c.name not in ignored})


def _active(db, model, pid, ids):
    if not ids:
        return {}
    return {
        r.id: r
        for r in db.query(model).filter(
            model.project_id == pid, model.deleted_at.is_(None), model.id.in_(ids)
        )
    }


def _related(db, pid, rows):
    cases = _active(db, TestCase, pid, {r["id"] for r in rows if r["kind"] != "web"})
    points = _active(db, TestPoint, pid, {c.test_point_id for c in cases.values()})
    requirements = _active(
        db, Requirement, pid, {c.requirement_id for c in cases.values() if c.requirement_id}
    )
    spec_ids = {p.api_spec_id for p in points.values() if p.api_spec_id}
    specs = (
        db.query(ApiSpec)
        .join(Document)
        .filter(Document.project_id == pid, Document.deleted_at.is_(None), ApiSpec.id.in_(spec_ids))
        .all()
        if spec_ids
        else []
    )
    # 只在服务内比较，不将请求、断言、原文或其可猜测的单字段摘要传给 CI。
    context = build(
        {
            "points": {k: _inputs(v) for k, v in points.items()},
            "requirements": {k: _inputs(v) for k, v in requirements.items()},
            "specs": {s.id: _inputs(s) for s in specs},
        }
    )
    return cases, points, requirements, context


def _decisions(draft):
    adopted = {}
    for note in draft.get("review_notes", []) if draft else []:
        if not note["current"]:
            continue
        for item in note["items"]:
            if item.get("case_id"):
                adopted.setdefault(item["case_id"], item)
    return adopted


def _action(item, case):
    if (
        item
        and not item.get("drifted")
        and item["action"] in ("keep", "edit", "retire")
        and case.version == item.get("written_version", item.get("version"))
        and case.name == item["source_label"]
        and case.expected_result in (item["before"], item.get("expected"))
    ):
        return item["action"]
    return None


def _functional(row, case, point, requirement, item, change):
    if (
        not case
        or not point
        or not requirement
        or case.requirement_id != point.requirement_id
        or not case.version
        or any(x.stale or obj_has_unresolved(x) for x in (case, point, requirement))
        or "rejected" in (case.status, point.review_status, requirement.review_status)
    ):
        return "needs_review"
    if action := _action(item, case):
        if action == "edit":
            row["selection"] = "priority"
        return "decision_" + action
    if isinstance(case.meta, dict) and case.meta.get("assistant_question"):
        return "pending_rule"
    if change and (change["source_id"] or change["preparation_id"]) == case.requirement_id:
        text = " ".join((case.name or "", case.expected_result or ""))
        row["hits"] = [k for k in focus_codes(text) if k in change["focus"]]
        if row["hits"]:
            row["selection"] = "priority"
            return "focus"
    if case.level == "P0":
        row["selection"] = "priority"
        return "high_risk"
    return "needs_review"


def _api(row, case, point, signature, representatives):
    row["selection"] = "include"
    request = case.request or {}
    row["ci"] = bool(
        str(request.get("method", "")).upper() in ("GET", "HEAD")
        and not requires_write(request)
        and request.get("body") is None
        and has_content_check(case)
    )
    history = row["history"]
    if history and (history["failed_run"] or history.get("error_run")):
        return "past_problem"
    if not row["ci"]:
        return "local_preview"
    if case.level == "P0" or point.priority == "P0":
        return "high_risk"
    if any(obj.locked or obj.manual_edited for obj in (case, point)) or case.quality_issues:
        return "protected"
    if signature in representatives:
        row.update(selection="defer", same_as=representatives[signature])
        return "equivalent"
    representatives[signature] = case.id
    return "direct" if row["priority"] == "changed" else "distinct"


def recommend(db, pid, rows, draft, change):
    """排序过的建议就地补上分组。调用方把数据与本机上下文一起绑定到同一快照。"""
    cases, points, requirements, context = _related(db, pid, rows)
    adopted = _decisions(draft)
    representatives = {}
    signatures = {}
    for row in rows:
        row.update(selection="review", reason="needs_review", ci=False, same_as=None, hits=[])
        if row["kind"] == "web":
            continue
        case = cases.get(row["id"])
        if not case:
            continue
        point = points.get(case.test_point_id)
        signature = _inputs(case, {"id", "batch_id", "created_at", "updated_at", "fingerprint"})
        signatures[case.id] = signature
        if row["kind"] == "functional":
            row["reason"] = _functional(
                row, case, point, requirements.get(case.requirement_id), adopted.get(case.id), change
            )
        elif row["selectable"] and point:
            row["reason"] = _api(row, case, point, signature, representatives)
    return build(dict(cases=signatures, context=context))
