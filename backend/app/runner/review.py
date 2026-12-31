"""从原执行输入和完整结果还原复测范围。只返回编号、版本和固定状态，不回传请求值。"""
import re
from collections import Counter

from fastapi import HTTPException
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.models import Environment, Execution, ExecutionResult, Project, TestCase
from app.reports import candidate
from app.runner import input_contract, sequence, service
from app.runner.outcomes import completed_record_problem
from app.runner.snapshot_fields import integer_field, saved_outcome


def _choice(case, stale, conflicts):
    req = case.request if isinstance(case.request, dict) else {}
    issues = service.selection_problems(case, case.project_id, stale, conflicts)
    method = str(req.get("method") or "GET").upper()
    path = str(req.get("path") or "").split("?")[0].split("#")[0]
    # 只展示路由模板，不返回绝对地址中的授权信息、查询串、请求头或参数值。
    if not path.startswith("/") or path.startswith("//"):
        path = ""
    defines, exports, uses = [], [], set()
    try:
        sequence.validate_config(req)
        for entry in req.get("variables") or []:
            uses |= sequence.referenced_names(entry.get("value")) - set(defines)
            defines.append(entry["name"])
        exports = [item["name"] for item in req.get("extract") or [] if item.get("required", True)]
        payload = {k: v for k, v in req.items() if k not in ("variables", "extract")}
        uses |= sequence.referenced_names([payload, case.assertions]) - set(defines)
        writes = input_contract.requires_write(req)
    except (sequence.VariableError, TypeError, AttributeError):
        issues.append("接口变量或提取配置不完整，请在用例详情核对")
        writes = True
    return dict(id=case.id, name=case.name, project_id=case.project_id, level=case.level, version=case.version,
                module_name=case.module_name or "", method=method if re.fullmatch("[A-Z]{2,12}", method) else "",
                path=path, problems=issues, defines=defines, exports=exports, uses=sorted(uses), writes=writes)


def _active_project(db, pid):
    if pid is None:
        return True
    project = db.get(Project, pid)
    return project is not None and project.status == "active"


def _cases(db, pid):
    return db.query(TestCase).filter(
        TestCase.project_id == pid, TestCase.deleted_at.is_(None),
        or_(TestCase.case_type == "api", TestCase.case_type.is_(None)),
    )


def choices(db, project_id, ids, keyword, level, page, size):
    pid = None if project_id == -1 else project_id
    if pid is not None and (not 0 < pid <= 2**63 - 1 or not _active_project(db, pid)):
        raise HTTPException(400, "请选择一个有效项目或未归属")
    query = _cases(db, pid)
    if ids is None:
        query = query.filter(TestCase.status == "approved", TestCase.stale.is_not(True))
    else:
        values = ids.split(",")
        if not 1 <= len(values) <= service.MAX_SELECTED_CASES or any(
                not re.fullmatch(r"[1-9][0-9]{0,18}", v) or int(v) > 2**63 - 1 for v in values):
            raise HTTPException(400, "请提供最多 200 个有效用例编号")
        query = query.filter(TestCase.id.in_([int(v) for v in values]))
    if level:
        if level not in ("P0", "P1", "P2", "P3"):
            raise HTTPException(400, "请选择有效优先级")
        query = query.filter(TestCase.level == level)
    term = keyword.strip()
    if re.fullmatch(r"#?[0-9]+", term):
        ident = term.removeprefix("#")
        query = query.filter(TestCase.id == (int(ident) if len(ident) <= 19 and int(ident) < 2**63 else -1))
    elif term:
        # 与展示一致，查询串、片段和其他请求值不参加搜索。通配符按普通字符处理。
        path = TestCase.request["path"].as_string()
        path = func.substr(path, 1, func.instr(path.concat("?"), "?") - 1)
        path = func.substr(path, 1, func.instr(path.concat("#"), "#") - 1)
        query = query.filter(or_(TestCase.name.icontains(term, autoescape=True),
                                 TestCase.module_name.icontains(term, autoescape=True),
                                 path.startswith("/") & ~path.startswith("//") & path.icontains(term, autoescape=True)))
    total = query.count()
    candidates = query.order_by(TestCase.level, TestCase.id.desc()).offset((page - 1) * size).limit(size).all()
    stale, conflicts = service._upstream_exclusions(db, candidates)
    return dict(items=[_choice(c, stale, conflicts) for c in candidates], total=total, page=page, size=size)


def _rows(db, run):
    # SQL 仅取比较所需字段，不读请求正文、响应明文或错误日志。
    snapshot = ExecutionResult.request_snapshot
    return db.query(
        ExecutionResult.id, ExecutionResult.status, ExecutionResult.case_id,
        integer_field(snapshot, "$.case_version").label("version"),
        snapshot["target_id"].as_string().label("target"),
        saved_outcome(snapshot).label("gap"),
        ExecutionResult.response_snapshot["status_code"].as_integer().label("http_code"),
    ).filter(ExecutionResult.execution_id == run.id).order_by(ExecutionResult.id).all()


def _pair_keyed(rows):
    # 顺序链按同一用例出现的次数配对，独立执行可在不同顺序中比较同一项。
    seen = Counter()
    pairs = {}
    for row in rows:
        seen[row.case_id] += 1
        pairs[row.case_id, seen[row.case_id]] = row
    return pairs


def _incomplete(run, rows):
    if run.status != "completed":
        return "任务未正常结束"
    if run.skipped_stale or run.skipped_conflict:
        return "原计划有失效或冲突项被排除"
    return completed_record_problem(run, rows)


def _valid_plan(run):
    ids = run.case_ids
    return (isinstance(ids, list) and bool(ids)
            and all(type(cid) is int and 0 < cid < 2**63 for cid in ids)
            and (run.execution_mode == "sequence" or
                 (run.execution_mode == "independent" and len(ids) == len(set(ids)))))


def _observation(run):
    value = candidate.observation(run)
    if value and re.fullmatch("[a-f0-9]{32}", value["plan_id"]) and value["build"].strip():
        return value
    return None


def _comparable(now, previous):
    if not previous or not _valid_plan(now) or not _valid_plan(previous) or previous.status != "completed":
        return False
    if (now.id <= previous.id or now.environment_id is None or
            (now.project_id, now.environment_id, now.execution_mode) !=
            (previous.project_id, previous.environment_id, previous.execution_mode)):
        return False
    if now.execution_mode == "sequence" and now.case_ids != previous.case_ids:
        return False
    # 冻结清单不与普通执行混用。不同构建可手动查原报告，不宣称同口径恢复。
    if now.candidate_binding is not None or previous.candidate_binding is not None:
        a, b = _observation(now), _observation(previous)
        if not a or not b or (a["plan_id"], a["build"]) != (b["plan_id"], b["build"]):
            return False
    return bool(set(now.case_ids or []) & set(previous.case_ids or []))


def _mismatch(a, b):
    if not isinstance(a.target, str) or not re.fullmatch("[0-9a-f]{64}", a.target) or a.target != b.target:
        return "目标地址不同或缺少快照"
    if (type(a.version) is not int or type(b.version) is not int or a.version < 1 or a.version != b.version):
        return "用例版本不同或缺少快照"
    return ""


def _compare(now, rows, old, before):
    problem = _incomplete(now, rows) or _incomplete(old, before)
    ordered = now.execution_mode == "sequence"
    if ordered and not problem and any(_mismatch(r, b) for r, b in zip(rows, before)):
        problem = "链路步骤版本或目标不一致"
    current, prior = _pair_keyed(rows), _pair_keyed(before)
    result = []
    for index, key in enumerate(dict.fromkeys([*current, *prior]), 1):
        a, b = current.get(key), prior.get(key)
        reason = problem
        state = "unverified"
        if not reason:
            if not a or not b:
                reason = "仅一侧有记录"
            elif mismatch := _mismatch(a, b):
                reason = mismatch
            elif a.status not in ("passed", "failed") or b.status not in ("passed", "failed"):
                reason = "有异常、跳过或前置阻断"
            elif a.status == "passed" and a.gap:
                reason = "本次通过缺少业务结果证据"
            elif b.status == "passed" and b.gap:
                reason = "基准通过缺少业务结果证据，请核对原始记录"
            elif a.status == "failed":
                state = "persistent" if b.status == "failed" else "new_failure"
            elif ordered and now.failed:
                reason = "本次整条链未通过"
            else:
                state = "recovered" if b.status == "failed" else "passed"
        result.append(dict(case_id=key[0], step=index if ordered else None, result_id=a.id if a else None,
                           previous_result_id=b.id if b else None, previous_status=b.status if b else "",
                           status=a.status if a else "", state=state, reason=reason))
    return result


def review_execution(db: Session, execution_id: int, against: int | None):
    run = db.get(Execution, execution_id)
    if not run:
        raise HTTPException(404, "执行记录不存在")
    rows = _rows(db, run)
    failures = [r for r in rows if r.status in ("failed", "error")]
    planned = run.case_ids if _valid_plan(run) else []
    retry = (planned if run.execution_mode == "sequence" else list(dict.fromkeys(r.case_id for r in failures))) if failures else []
    blocked = []
    observation = _observation(run)
    if not planned:
        blocked.append("原执行计划不完整，无法自动复测")
    env = db.get(Environment, run.environment_id) if run.environment_id else None
    if run.status not in ("completed", "failed", "cancelled", "interrupted", "error"):
        blocked.append("任务尚未结束")
    if run.candidate_binding is not None and not observation:
        blocked.append("原清单记录不完整，请回报告重新核对")
    if not _active_project(db, run.project_id) or not env or env.deleted_at or env.project_id != run.project_id:
        blocked.append("原项目或环境已不可用")
    elif any(r.target != input_contract.target_id(env.base_url) for r in rows if r.case_id in retry):
        blocked.append("目标地址已变化或缺少地址快照，请重新选例")
    if not retry:
        blocked.append("没有可复测的失败或异常用例")
    elif any(type(cid) is not int or cid < 1 for cid in retry) or not set(retry).issubset(planned):
        blocked.append("结果与原计划不符，无法还原复测范围")
        retry = []
    elif len(retry) > service.MAX_SELECTED_CASES:
        blocked.append("复测范围超过 200 条，请分批选例")
        retry = []
    elif (run.execution_mode == "sequence" and [r.case_id for r in rows] != planned[:len(rows)]) or (
            run.status == "completed" and completed_record_problem(run, rows)):
        blocked.append("原执行记录与计划不一致，请核对后重新选例")
    current = {c.id: c for c in _cases(db, run.project_id).filter(TestCase.id.in_(retry))}
    stale, conflicts = service._upstream_exclusions(db, current.values())
    versions = {}
    for row in rows:
        versions.setdefault(row.case_id, set()).add(row.version)
    changed = set()
    for ident in dict.fromkeys(retry):
        case = current.get(ident)
        issues = service.selection_problems(case, run.project_id, stale, conflicts)
        if issues:
            blocked.append(f"用例 #{ident} 不可用，" + "、".join(issues))
        elif versions.get(ident) != {case.version} or not case.version:
            # 顺序链中断时可能没有后续用例的原版本。带回全链前也需要明确核对。
            changed.add(ident)

    previous = db.query(Execution).filter(
        Execution.project_id == run.project_id, Execution.environment_id == run.environment_id,
        Execution.execution_mode == run.execution_mode, Execution.id < run.id, Execution.status == "completed",
    ).order_by(Execution.id.desc()).limit(100).all()
    comparison = []
    if against is not None:
        baseline = db.get(Execution, against)
        if not _comparable(run, baseline):
            raise HTTPException(409, "需要同项目、同环境、更早且范围可比的记录。顺序链和版本清单必须一致")
        comparison = _compare(run, rows, baseline, _rows(db, baseline))
    return dict(id=run.id, project_id=run.project_id, environment_id=run.environment_id,
                mode=run.execution_mode, plan_id=observation["plan_id"] if observation else None,
                retry_ids=retry, failed_count=sum(r.status == "failed" for r in rows),
                error_count=sum(r.status == "error" for r in rows), changed_ids=sorted(changed), blocked=blocked,
                previous=[dict(id=r.id, name=r.name, total=r.total, failed=r.failed)
                          for r in previous if _comparable(run, r)], comparison=comparison)


def result_position(db: Session, project_id: int, execution_id: int, result_id: int):
    pid = None if project_id == -1 else project_id
    row = db.query(ExecutionResult.case_id).join(Execution, ExecutionResult.execution_id == Execution.id).filter(
        Execution.id == execution_id, Execution.project_id == pid, ExecutionResult.id == result_id,
    ).one_or_none()
    if row is None:
        raise HTTPException(404, "当前项目和执行中找不到这条结果，请回到报告刷新")
    position = db.query(ExecutionResult.id).filter(
        ExecutionResult.execution_id == execution_id, ExecutionResult.id < result_id,
    ).count()
    return dict(execution_id=execution_id, result_id=result_id, project_id=pid, case_id=row.case_id, position=position)
