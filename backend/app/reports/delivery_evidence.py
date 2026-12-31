"""只取核验结论和证据位置。报告不返回人工实际值、请求、响应、定位器或错误原文。"""
from collections import defaultdict
from datetime import datetime

from app.e2e.evidence import cleanup_complete, count_measurement, run_warning
from app.models import E2ERun, E2EStepResult
from app.reports import candidate, worksheet


def sheet_key(sheet):
    return candidate._seal({"items":sheet.items, "cleanup":sheet.cleanup, "preparation":sheet.preparation})


def _without_capture(snapshots):
    # 与 service._RunPlan.key 相同的兼容规则。旧场景的取证时间是动态生成的。
    return [{**s, "source":{k:v for k,v in (s.get("source") or {}).items() if k != "captured_at"}}
            for s in snapshots]


def _web_steps(db, run_ids):
    row = E2EStepResult
    by_run = defaultdict(list)
    for step in db.query(row.id, row.run_id, row.scenario_id, row.scenario_version, row.step_index,
                         row.phase, row.round, row.action, row.status, count_measurement(row)).filter(
                             row.run_id.in_(run_ids)).order_by(row.id):
        by_run[step.run_id].append(step)
    return by_run


def _web_gap(plan, current, run, steps):
    scope = plan.scope
    binding = dict(plan_id=plan.plan_id, build=scope.build, source="manual", key=plan.web_key)
    if (run.config_snapshot.get("delivery") != binding or run.suite_id != scope.web_suite_id
            or run.environment_id != scope.web_environment_id or run.execution_mode != "regression"
            or run.trigger_type != "manual"):
        return "执行环境、构建或来源与范围不符"
    if not current or current.key() != plan.web_key:
        return "Web 范围已变化，需重新冻结"
    if (not run.started_at or not run.finished_at
            or not datetime.fromisoformat(plan.frozen_at) <= run.started_at <= run.finished_at):
        return "执行尚未结束或时间记录不完整"
    try:
        if _without_capture(current.executable) != _without_capture(run.scenario_snapshot):
            return "执行快照与冻结范围不一致"
    except (TypeError, AttributeError):
        return "执行快照不完整"
    if run.status != "passed":
        return "整次执行未通过，请检查前置、主体和清理"
    return run_warning(run, steps, not cleanup_complete(run.scenario_snapshot, steps))


class Evidence:
    def __init__(self, payload):
        self.payload = payload
        self.plan = payload.plan
        self.scope = self.plan.scope
        self.blocks, self.gaps, self.reviews = [], [], []
        self.members = {row["key"]: dict(row, status="missing", reason="未关联证据，需补测")
                        for row in self.plan.members}

    def rows(self, kind):
        return [item for item in self.members.values() if item["kind"] == kind]

    def manual(self, sheet):
        if not sheet or sheet_key(sheet) != self.plan.sheet_key:
            self.gaps.append("人工核验单已失效或范围发生变化，请重新检查")
            return
        statuses, cleanup = worksheet._assessment(sheet)
        if cleanup == "failed":
            self.blocks.append("人工核验单清理失败，需先处理残留")
        elif cleanup == "pending":
            self.gaps.append("请在最后一次人工观察后登记清理结果")
        labels = dict(missing="尚未观察或操作受阻", failed="人工观察失败",
                      review="复测通过，需复核首次失败", passed="已完成人工核验")
        events, first = {}, {}
        for i, entry in enumerate(sheet.events, 1):
            sid = entry["item_id"]
            events[sid] = i
            if entry["status"] == "failed":
                first.setdefault(sid, i)
        for row in self.rows("manual"):
            sid = row["id"]
            status = statuses[sid]
            row.update(status=status, reason=labels[status], event=events.get(sid), first_failure=first.get(sid),
                       cleanup=cleanup, cleanup_event=events.get(None), sheet_revision=sheet.revision)
            if status != "failed" and cleanup in {"failed", "pending"}:
                row.update(status="missing", reason="清理失败" if cleanup == "failed" else "清理待确认")

    def api(self, db):
        payload = self.payload
        data = candidate.assess(db, candidate.Assessment(plan=self.scope.api, observed_build=payload.observed_build,
                                reviewer=payload.reviewer, cleanup_confirmed=payload.cleanup_confirmed),
                                include_result=True)
        states = {"passed":("passed","清单内同版执行通过"), "blocked":("failed","接口断言失败"),
                  "needs_review":("review","复跑通过，需复核原失败或异常"),
                  "insufficient":("missing","缺少同版有效证据，请核对清单和目标")}
        for item in data["items"]:
            status, reason = states[item["status"]]
            row = self.members[f"api:{item['id']}"]
            row.update(status=status, reason=reason, execution_id=item["execution_id"], result_id=item.get("result_id"),
                       first_failure=item["failure_id"], failure_result_id=item.get("failure_result_id"))
        # 跨用例约束、版本回查等风险不一定属于某一行。沿用接口清单的原结论。
        self.blocks.extend(data["blocks"])
        self.gaps.extend(data["gaps"])
        self.reviews.extend(data["reviews"])

    def web(self, db, current):
        pid = self.scope.project_id
        plan = self.plan
        runs = db.query(E2ERun).filter(
            E2ERun.project_id == pid, E2ERun.id > plan.web_boundary,
            E2ERun.config_snapshot["delivery"]["plan_id"].as_string() == plan.plan_id,
        ).order_by(E2ERun.id.desc()).all()
        if current is None or current.key() != plan.web_key:
            self.gaps.append("Web 范围已变化，需重新冻结")
        if not runs:
            self.gaps.append("请从本次范围发起 Web 执行，普通执行不计入")
            return
        by_run = _web_steps(db, [r.id for r in runs])
        run = runs[0]
        steps = by_run[run.id]
        gap = _web_gap(plan, current, run, steps)
        issues = {}
        interrupted = None
        for previous in reversed(runs):
            located = False
            for step in by_run[previous.id]:
                if step.scenario_id and step.status in {"failed", "error"}:
                    issues.setdefault(step.scenario_id, previous.id)
                    located = True
            if not located and previous.status in {"failed", "error", "cancelled", "interrupted"}:
                interrupted = interrupted or previous.id
        if any(s.status == "failed" and (s.phase == "teardown" or s.action.startswith("cleanup:")) for s in steps):
            self.blocks.append(f"Web 执行 #{run.id} 清理失败，请处理残留")
        if run.status == "failed" or any(s.status == "failed" for s in steps):
            self.blocks.append(f"Web 执行 #{run.id} 有失败")
        if gap:
            self.gaps.append(f"Web 执行 #{run.id} · {gap}")
        failures = {}
        for step in steps:
            if step.status == "failed":
                failures.setdefault(step.scenario_id, step)
        for row in self.rows("web"):
            sid = row["id"]
            first = issues.get(sid)
            row.update(run_id=run.id, first_failure=first, interrupted_run=interrupted)
            if sid in failures:
                row.update(status="failed", reason="场景或清理失败", step_id=failures[sid].id)
            elif row["skipped"]:
                row.update(reason="冻结时已停用或未审核，本次跳过")
            elif gap:
                row.update(reason=gap)
            elif first or interrupted:
                row.update(status="review", reason="复跑通过，需复核原执行的失败或异常")
            else:
                row.update(status="passed", reason="场景、断言和清理证据齐全")

    def finish(self):
        same = self.payload.observed_build == self.scope.build
        if not same:
            self.gaps.append("执行前后的构建标识不一致或未核实")
        if not self.payload.cleanup_confirmed:
            self.gaps.append("尚未确认清理完成或无需清理")
        if not self.payload.reviewer:
            self.reviews.append("缺少人工复核人")
        for row in self.members.values():
            if row["status"] == "failed":
                continue
            if not same and row["status"] != "missing":
                row.update(status="missing", reason="构建不一致或未核实")
            elif not self.payload.cleanup_confirmed and row["status"] == "passed":
                row.update(status="missing", reason="清理尚未确认")
        for reasons in (self.blocks, self.gaps, self.reviews):
            reasons[:] = list(dict.fromkeys(reasons))
