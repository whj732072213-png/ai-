"""Compare saved step identities with the execution snapshot, independent of runner totals."""
from collections import Counter, defaultdict, deque

from sqlalchemy import case

from app.e2e.validation import ASSERT_ACTIONS, REPEAT_MAX_TIMES


def count_measurement(model):
    """Select only count observations, never hydrate text/input values in report queries."""
    return case((model.action.in_(("assert_count", "cleanup:assert_count")), model.actual)).label("actual")


def saved_count_matches(plan, row):
    if plan.get("action") != "assert_count":
        return True
    actual = getattr(row, "actual", None)
    # Identity-only callers lack the column. A NULL from the database is missing evidence.
    if "expected" not in plan and not hasattr(row, "actual"):
        return True
    return count_matches(plan, {"actual": actual})


def cleanup_complete(snapshots, rows):
    expected = Counter()
    checks = defaultdict(deque)
    for item in snapshots:
        steps = item.get("cleanup_steps") or []
        if not steps:
            continue
        owner = (item.get("scenario_id"), item.get("version"), item.get("phase", "main"))
        expected[owner, 199, "cleanup:result"] += 1
        for index, step in enumerate(steps):
            key = owner, 100 + index, "cleanup:" + step["action"]
            expected[key] += 1
            if step["action"] == "assert_count":
                checks[key].append(step)
    observed = Counter()
    for row in rows:
        if not row.action.startswith("cleanup:"):
            continue
        if row.status != "passed":
            return False
        owner = (getattr(row, "scenario_id", None), row.scenario_version, row.phase)
        key = owner, row.step_index, row.action
        if row.action == "cleanup:assert_count" and (not checks[key] or not saved_count_matches(checks[key].popleft(), row)):
            return False
        observed[key] += 1
    return expected == observed


def step_gap(snapshots, rows):
    """Repeated actions share their parent's index. Compare each round in execution order."""
    if not cleanup_complete(snapshots, rows):
        return "清理步骤缺失、重复或未成功"
    if any(r.status != "passed" for r in rows if not r.action.startswith("scenario:")):
        return "存在未通过或跳过的步骤"
    if all("steps" not in s for s in snapshots):
        # Old imports only carry a scenario id/version. Keep their explicit assertion requirement.
        return "" if len(snapshots) == 1 and any(r.action in ASSERT_ACTIONS for r in rows) else "缺少同版断言"
    expected = []
    plans = []
    for snap in snapshots:
        owner = (snap.get("scenario_id"), snap.get("version"), snap.get("phase", "main"))
        before = len(expected)
        for index, step in enumerate(snap.get("steps") or []):
            if step.get("action") == "repeat":
                times = step.get("times")
                if type(times) is not int or not 1 <= times <= REPEAT_MAX_TIMES:
                    return "循环次数无效"
                for number in range(1, times + 1):
                    for child in step.get("steps") or []:
                        plans.append(child)
                        expected.append((owner, index, number, child.get("action")))
            plans.append(step)
            expected.append((owner, index, 0, step.get("action")))
        if not any(action in ASSERT_ACTIONS for _, _, _, action in expected[before:]):
            return "场景未计划可核验断言"
    steps = [r for r in rows if not r.action.startswith(("scenario:", "cleanup:")) and r.action != "repeat:round"]
    actual = [((getattr(r, "scenario_id", None), r.scenario_version, r.phase), r.step_index, r.round, r.action)
              for r in steps]
    if actual != expected:
        return "步骤与冻结计划不符，请检查场景版本、阶段、顺序、循环轮次和遗漏"
    for plan, row in zip(plans, steps):
        if not saved_count_matches(plan, row):
            return f"场景 #{row.scenario_id} 第 {row.step_index + 1} 步数量记录缺失或与预期不符。"
    return ""


def run_warning(run, rows, residue):
    """Raw outcome stays immutable. Only complete runs may be displayed as verified."""
    if run.status != "passed":
        return ""
    if residue:
        return "清理未确认，请先回查测试数据。"
    if (not run.total_count or run.passed_count != run.total_count or run.failed_count or run.error_count
            or run.skipped_count or run.blocked_count):
        return "场景未全部通过，请检查跳过、阻塞或异常记录。"
    plan = run.scenario_snapshot or []
    if len(plan) != run.total_count or not all(s.get("steps") for s in plan):
        return "缺少完整的执行计划，无法核对全部步骤。"
    if not any(s.get("phase", "main") == "main" for s in plan):
        return "没有执行主体场景。"
    expected = [(s.get("scenario_id"), s.get("version"), s.get("phase", "main")) for s in plan]
    results = [(r.scenario_id, r.scenario_version, r.phase) for r in rows
               if r.action == "scenario:result" and r.status == "passed"]
    if results != expected or any(r.status != "passed" for r in rows if r.action.startswith("scenario:")):
        return "场景结果与执行计划不符。"
    skipped = sum(row.status == "skipped" for row in rows)
    if skipped:
        return f"有 {skipped} 个步骤被跳过。请核对触发条件和本轮验证范围。"
    return step_gap(plan, rows)


def count_matches(plan, row):
    if plan.get("action") != "assert_count":
        return True
    data = row.get("actual") or {}
    if not isinstance(data, dict):
        return False
    values = (plan.get("expected"), data.get("expected"), data.get("observed"))
    return (data.get("operator") == "equals" and all(type(n) is int and n >= 0 for n in values)
            and len(set(values)) == 1)


def _validate_success_steps(planned, rows, mode):
    """Match the wire order before persisting. Only conditional or smoke skips are legal."""
    cursor = iter(rows)
    checked = False

    def consume(index, action, number=0, child=None, optional=False):
        row = next(cursor, {})
        status = row.get("status")
        if (type(row.get("index")) is not int or row["index"] != index or row.get("action") != action
                or type(row.get("round", 0)) is not int or row.get("round", 0) != number
                or row.get("subIndex") != child or (child is not None and type(row.get("subIndex")) is not int)
                or (status != "PASSED" and not (optional and status == "SKIPPED"))):
            raise ValueError(f"Runner 第 {index + 1} 步与执行计划不符")
        if status == "PASSED" and action == "assert_count":
            plan = planned[index] if child is None else planned[index]["steps"][child]
            if not count_matches(plan, row):
                raise ValueError(f"Runner 第 {index + 1} 步缺少一致的数量实测值")
        return status == "PASSED"

    for index, step in enumerate(planned):
        action = step["action"]
        conditional = bool(step.get("when"))
        if action == "repeat":
            # A skipped loop only has a parent row. A completed loop includes each round summary.
            if mode == "smoke":
                if consume(index, action, optional=True):
                    raise ValueError("Runner 未按计划跳过循环")
                continue
            times = step.get("times")
            if type(times) is not int or not 1 <= times <= REPEAT_MAX_TIMES:
                raise ValueError("Runner 循环次数异常")
            for number in range(1, times + 1):
                for child, sub in enumerate(step["steps"]):
                    passed = consume(index, sub["action"], number, child, bool(sub.get("when")))
                    checked |= passed and sub["action"] in ASSERT_ACTIONS
                consume(index, "repeat:round", number)
        passed = consume(index, action, optional=conditional and action != "repeat")
        checked |= passed and action in ASSERT_ACTIONS
    if not checked or next(cursor, None) is not None:
        raise ValueError("Runner 无有效断言或存在计划外步骤")


def validate_success(snapshot, result, mode):
    """A malformed success must never reach stats, reports or downstream gates as passed."""
    scenes = result.get("scenarios") or []
    counts = result.get("counts") or {}
    if len(scenes) != len(snapshot) or not any(p.get("phase", "main") == "main" for p in snapshot):
        raise ValueError("Runner 缺少主体或返回场景数与计划不符")
    totals = Counter()
    for plan, scene in zip(snapshot, scenes):
        phase = plan.get("phase", "main")
        status = str(scene.get("status") or "").lower()
        if scene.get("name") != plan.get("name"):
            raise ValueError("Runner 场景与冻结计划不符")
        if phase != scene.get("phase", "main") or (phase != "teardown" and status != "passed"):
            raise ValueError("Runner 通过结果与场景阶段或状态不符")
        if status not in ("passed", "failed", "error", "skipped", "cancelled"):
            raise ValueError("Runner 返回未知状态")
        if status == "passed":
            _validate_success_steps(plan.get("steps") or [], scene.get("steps") or [], mode)
        totals[status] += 1
    totals["total"] = len(snapshot)
    for field in ("total", "passed", "failed", "error", "cancelled", "skipped"):
        value = counts.get(field, 0)
        if type(value) is not int or value != totals[field]:
            raise ValueError("Runner 汇总与逐场景结果不一致")
