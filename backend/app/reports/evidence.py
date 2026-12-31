"""Evaluate current checks separately from the historical trace. Never authorize a release."""
from collections import defaultdict
from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.core.conflict import obj_has_unresolved
from app.runner.input_contract import target_id
from app.runner.outcomes import MESSAGES, completed_record_problem, outcome_gaps
from app.runner.snapshot_fields import integer_field, saved_outcome
from app.testpoint.requirement_rules import ApprovalSources, semantic_approval_blocked
from app.e2e.case_draft import case_content_hash
from app.e2e.evidence import count_measurement, step_gap
from app.models import (
    Document, E2EEnvironment, E2ERun, E2EStepResult, Environment, Execution,
    ExecutionResult, Project, TestCase,
)


@dataclass
class Attempt:
    run: object
    version: int | None
    status: str
    reason: str = ""
    interrupted: bool = False
    result_id: int | None = None

    def reference(self, kind, asset_id):
        value = {"kind": kind, "asset_id": asset_id, "run_id": self.run.id}
        if kind == "api" and self.result_id:
            value["result_id"] = self.result_id
        return value

    @property
    def needs_review_on_retry(self):
        return (self.status == "failed" or self.interrupted
                or self.run.status in ("failed", "cancelled", "interrupted", "error"))


def _api_attempt(run, rows, record_problem, target):
    versions = {r.version for r in rows}
    version = next(iter(versions)) if len(versions) == 1 else None
    if any(r.status == "failed" for r in rows):
        return Attempt(run, version, "failed", "断言失败")
    if any(r.status == "error" for r in rows):
        return Attempt(run, version, "incomplete", "请求异常或被前置步骤阻断", interrupted=True)
    if run.execution_mode == "sequence" and run.failed:
        return Attempt(run, version, "incomplete", "顺序业务链未全部通过，本步成功不足以证明最终结果", interrupted=True)
    # A terminal record that claims completion but contradicts the runner contract
    # must stay visible after a later success, even if no row survived.
    if record_problem:
        return Attempt(run, version, "incomplete", record_problem, interrupted=True)
    if not target or any(r.target != target for r in rows):
        return Attempt(run, version, "incomplete", "执行目标地址已变化或缺少地址快照")
    if run.status != "completed" or run.skipped_stale or run.skipped_conflict:
        return Attempt(run, version, "incomplete", "执行未完成或明细与计划不符")
    if not rows or any(r.status != "passed" for r in rows):
        return Attempt(run, version, "incomplete", "缺少成功的响应或结果", interrupted=True)
    return Attempt(run, version, "passed")


def _web_attempt(run, snapshots, steps):
    version = snapshots[0].get("version")
    rows = [r for r in steps if r.scenario_version == version]
    results = [r for r in rows if r.action == "scenario:result"]
    if any(r.status == "failed" and not r.action.startswith("cleanup:") for r in rows):
        return Attempt(run, version, "failed", "场景失败")
    if run.status != "passed":
        return Attempt(run, version, "incomplete", "整批未通过")
    if (run.skipped_count or run.error_count or run.failed_count or run.blocked_count
            or run.passed_count != run.total_count or not run.total_count):
        return Attempt(run, version, "incomplete", "整批结果不完整或有跳过", interrupted=True)
    if (len(results) != len(snapshots) or any(item.get("version") != version for item in snapshots)
            or any(r.status != "passed" for r in results)):
        return Attempt(run, version, "incomplete", "缺少同版场景结果", interrupted=True)
    if len(rows) != len(steps):
        return Attempt(run, version, "incomplete", "场景明细混入其他版本", interrupted=True)
    gap = step_gap(snapshots, rows)
    if gap:
        return Attempt(run, version, "incomplete", gap, interrupted=True)
    return Attempt(run, version, "passed")


def has_content_check(case):
    return any(isinstance(a, dict) and "expect" in a and
               ((a.get("type") == "jsonpath" and isinstance(a.get("path"), str) and a["path"].strip()) or
                (a.get("type") == "contains" and str(a.get("expect") or "").strip()))
               for a in case.assertions or [])


def load_api(db, wanted, history, *, after=0):
    if not wanted:
        return
    runs = db.query(Execution.id, Execution.case_ids, Execution.total, Execution.status, Execution.execution_mode,
                    Execution.environment_id, Execution.project_id, Execution.finished_at,
                    Execution.started_at, Execution.passed, Execution.failed,
                    Execution.skipped_stale, Execution.skipped_conflict, Execution.error_code, Execution.return_code,
                    Execution.candidate_binding).filter(
                        Execution.id > after).order_by(Execution.id.desc())
    selected = []
    for run in runs:
        ids = set(run.case_ids or []) & wanted.keys()
        if any(wanted[i] == run.project_id for i in ids):
            selected.append(run)
    if not selected:
        return
    targets = {(eid, pid):target_id(url) for eid, pid, url in db.query(
        Environment.id, Environment.project_id, Environment.base_url).filter(Environment.deleted_at.is_(None))}
    planned = {cid for run in selected for cid in run.case_ids}
    cases = {c.id: c for c in db.query(
        TestCase.id, TestCase.project_id, TestCase.requirement_id, TestCase.test_point_id,
        TestCase.version, TestCase.assertions, TestCase.request, TestCase.status, TestCase.stale, TestCase.deleted_at,
    ).filter(TestCase.id.in_(planned))}
    rows = defaultdict(list)
    for r in db.query(
        ExecutionResult.id, ExecutionResult.execution_id, ExecutionResult.case_id, ExecutionResult.status,
        ExecutionResult.request_snapshot["target_id"].as_string().label("target"),
        integer_field(ExecutionResult.request_snapshot, "$.case_version").label("version"),
        ExecutionResult.response_snapshot["status_code"].as_integer().label("http_code"),
        saved_outcome(ExecutionResult.request_snapshot).label("outcome_code"),
    ).filter(ExecutionResult.execution_id.in_([run.id for run in selected])).order_by(ExecutionResult.id):
        rows[r.execution_id].append(r)
    for run in selected:
        actual = rows[run.id]
        by_case = defaultdict(list)
        for r in actual:
            by_case[r.case_id].append(r)
        record_problem = completed_record_problem(run, actual)
        sequence = run.execution_mode == "sequence"
        # Legacy runs have no saved reason. Only consult the same version
        # of the reviewed inputs. Never count a changed or deleted tail.
        current = [cases[cid] for cid in run.case_ids if cid in cases
                   and cases[cid].project_id == run.project_id and cases[cid].status == "approved"
                   and not cases[cid].stale and not cases[cid].deleted_at
                   and by_case[cid] and all(r.version == cases[cid].version for r in by_case[cid])]
        gaps = outcome_gaps(current, sequence=sequence)
        for cid in set(run.case_ids) & wanted.keys():
            if wanted[cid] == run.project_id:
                target = targets.get((run.environment_id, run.project_id))
                attempt = _api_attempt(run, by_case[cid], record_problem, target)
                if sequence and attempt.status == "passed" and len(current) != len(run.case_ids):
                    # A changed tail invalidates evidence, not the original run's own integrity.
                    attempt = Attempt(run, attempt.version, "incomplete", "业务链用例已变化或不再有效")
                saved = next((r.outcome_code for r in by_case[cid] if r.outcome_code), None)
                reason = saved or gaps.get(cid)
                if attempt.status == "passed" and reason:
                    attempt = Attempt(run, attempt.version, "incomplete", MESSAGES.get(reason, "执行结果需复核"))
                # 同一链路可能重复使用相同用例。按结论指向具体的一次，不能用最后一行覆盖先前失败。
                members = by_case[cid]
                if members:
                    relevant = next((r for r in members if r.status == "failed"), None)
                    relevant = relevant or next((r for r in members if r.status == "error"), None)
                    relevant = relevant or next((r for r in members if r.outcome_code), members[-1])
                    attempt.result_id = relevant.id
                history["api", cid].append(attempt)


def _load_web(db, wanted, history):
    if not wanted:
        return
    runs = {}
    snapshots = defaultdict(list)
    for run in db.query(E2ERun).order_by(E2ERun.id.desc()):
        for item in run.scenario_snapshot or []:
            if not isinstance(item, dict):
                continue
            sid = item.get("scenario_id")
            if sid in wanted and wanted[sid] == run.project_id:
                snapshots[run.id, sid].append(item)
                runs[run.id] = run
    if not runs:
        return
    steps = defaultdict(list)
    for row in db.query(E2EStepResult.run_id, E2EStepResult.scenario_id, E2EStepResult.scenario_version,
                        E2EStepResult.status, E2EStepResult.action, E2EStepResult.step_index,
                        E2EStepResult.phase, E2EStepResult.round, count_measurement(E2EStepResult)).filter(
                            E2EStepResult.run_id.in_(runs.keys())).order_by(E2EStepResult.id):
        steps[row.run_id, row.scenario_id].append(row)
    for key, items in snapshots.items():
        rid, sid = key
        history["e2e", sid].append(_web_attempt(runs[rid], items, steps[key]))


class EvidenceIndex:
    """Bulk-load runs by planned membership, including attempts which produced no result."""

    def __init__(self, db: Session, cases, scenarios):
        self.db = db
        self.approval_sources = ApprovalSources(db, cases)
        self.projects = {pid for pid, in db.query(Project.id).filter(Project.status == "active")}
        self.documents = set(db.query(Document.id, Document.project_id).filter(Document.deleted_at.is_(None)))
        self.environments = {
            "api": set(db.query(Environment.id, Environment.project_id).filter(Environment.deleted_at.is_(None))),
            "e2e": set(db.query(E2EEnvironment.id, E2EEnvironment.project_id).filter(
                E2EEnvironment.deleted_at.is_(None), E2EEnvironment.enabled.is_(True))),
        }
        self.history = defaultdict(list)
        load_api(db, {c.id: c.project_id for c in cases if c.case_type == "api"}, self.history)
        _load_web(db, {s.id: s.project_id for s in scenarios}, self.history)

    def assess(self, requirement, points, cases, scenarios):
        issues = []
        executions = []
        passed = failed = 0
        retry_sources, failure_sources = [], []
        environments = defaultdict(set)
        pid = requirement.project_id
        if pid not in self.projects or (requirement.document_id, pid) not in self.documents:
            issues.append("项目或文档无效，需确认归属")
        if requirement.stale or requirement.review_status != "approved" or obj_has_unresolved(requirement):
            issues.append("需求失效、未审核或存在未解决冲突")
        point_map = {p.id: p for p in points}
        case_map = {c.id: c for c in cases}
        sources = {s.source_test_case_id for s in scenarios}
        checks = [("api", c, c.version) for c in cases if c.case_type == "api"]
        checks.extend(("e2e", s, s.current_version) for s in scenarios)
        unbound = [c for c in cases if c.case_type != "api" and c.id not in sources]
        for c in unbound:
            issues.append(f"用例 #{c.id} 暂无已审启用的 Web 验证")
        for c in cases:
            p = point_map.get(c.test_point_id)
            if (not p or p.stale or p.review_status != "approved" or obj_has_unresolved(p)
                    or obj_has_unresolved(c) or semantic_approval_blocked(self.db, p, sources=self.approval_sources)
                    or semantic_approval_blocked(self.db, c, sources=self.approval_sources)):
                issues.append(f"用例 #{c.id} 或所属测试点需复核")
        for kind, asset, version in checks:
            api = kind == "api"
            name = ("接口" if api else "Web") + f" #{asset.id}"
            history = self.history[kind, asset.id]
            if not history:
                issues.append(f"{name} 未执行")
                continue
            attempt = history[0]
            run = attempt.run
            executions.append({
                "kind": kind, "execution_id" if api else "run_id": run.id,
                "case_id" if api else "scenario_id": asset.id,
                **({"result_id": attempt.result_id} if api and attempt.result_id else {}),
                "status": attempt.status, "environment_id": run.environment_id,
                "version": attempt.version, "finished_at": run.finished_at.isoformat() if run.finished_at else None,
            })
            if not version or attempt.version != version:
                issues.append(f"{name} 缺少当前版本 v{version} 的结果")
                continue
            if (run.environment_id, pid) not in self.environments[kind]:
                issues.append(f"{name} 环境已失效或归属不符")
                continue
            environments[kind].add(run.environment_id)
            if not api and asset.source_test_case_id is not None:
                source = case_map.get(asset.source_test_case_id)
                if (not source or source.version != asset.source_case_version
                        or (asset.source_case_hash and case_content_hash(source) != asset.source_case_hash)):
                    issues.append(f"{name} 来源用例已变化")
                    continue
            if attempt.status != "passed":
                if attempt.status == "failed":
                    failed += 1
                    failure_sources.append(attempt.reference(kind, asset.id))
                issues.append(f"{name} {attempt.reason}")
                continue
            if api and not has_content_check(asset):
                issues.append(f"{name} 缺少内容断言，状态码或结构检查不足")
                continue
            previous = next((a for a in reversed(history) if a.version in (None, version) and a.needs_review_on_retry), None)
            if previous:
                issues.append(f"{name} 复跑通过，需核对原失败或异常记录 #{previous.run.id}")
                retry_sources.append(previous.reference(kind, asset.id))
            else:
                passed += 1
        if any(len(group) > 1 for group in environments.values()):
            issues.append("同一执行类型混用了多个环境")
        total = len(checks) + len(unbound)
        retries = len(retry_sources)
        if failed:
            state = "partial" if passed or retries else "failed"
        elif not points:
            state = "no_testpoint"
        elif not cases:
            state = "pending_review"
        elif not executions:
            state = "not_executed"
        elif len(issues) > retries or not total:
            state = "insufficient"
        elif retries:
            state = "needs_review"
        else:
            state = "passed"
        evidence = dict(total=total, passed=passed, failed=failed, review=retries, issues=issues,
                        missing=total-passed-failed-retries, release_authorized=False)
        if retry_sources:
            evidence["retry_sources"] = retry_sources
        if failure_sources:
            evidence["failure_sources"] = failure_sources
        return state, executions, evidence
