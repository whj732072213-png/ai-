"""按保存的对象和规则一一匹配。对照只保存报告内的序号，不复制原文或改写旧报告。"""
from collections import defaultdict, deque

from app.models import Project, QualityCheck

_ASSETS = {"requirement": "requirements", "test_point": "points", "test_case": "cases"}


def original_report(db, report_id, project_id, scope, job_id, trigger):
    if trigger != "manual" or job_id is not None:
        raise ValueError("仅支持手动复查原报告")
    source = db.get(QualityCheck, report_id)
    if not source or source.project_id != project_id or source.scope != scope:
        raise ValueError("原报告不存在或项目、检查范围已改变，请重新选择报告")
    if project_id is not None:
        project = db.get(Project, project_id)
        if not project or project.status != "active":
            raise ValueError("原项目已不可用")
    if not isinstance(source.issues, list) or not all(isinstance(item, dict) for item in source.issues):
        raise ValueError("原报告缺少问题明细，无法复查")
    return source


def _complete(summary, issues):
    return (isinstance(summary, dict) and summary.get("truncated") is False
            and type(summary.get("total")) is int and len(issues) == summary["total"]
            and all(sum(i.get("level") == level for i in issues) == summary.get(level)
                    for level in ("error", "warning", "info")))


def _identity(item, project_id):
    kind, ident = item.get("object_type"), item.get("object_id")
    pid = item.get("object_project_id", project_id)
    if (not isinstance(kind, str) or kind not in _ASSETS or type(ident) is not int or ident < 1
            or (project_id is None and "object_project_id" not in item)
            or (pid is not None and (type(pid) is not int or pid < 1))
            or (project_id and project_id != pid)):
        return None
    code, field = item.get("code"), item.get("field", "")
    links = [item.get(k) for k in ("requirement_id", "test_point_id", "related_id")]
    if (not isinstance(code, str) or not code or not isinstance(field, str)
            or any(v is not None and (type(v) is not int or v < 1) for v in links)):
        return None
    return (kind, ident, pid, code, field, *links)


def compare(source, data, issues, summary):
    previous = source.issues
    old_summary = source.sections.get("issue_summary") if isinstance(source.sections, dict) else None
    before_complete = _complete(old_summary, previous)
    after_complete = _complete(summary, issues)
    active = {(kind, row.id, row.project_id) for kind, key in _ASSETS.items() for row in data[key]}
    indexed = defaultdict(deque)
    older_owners = defaultdict(set)
    for i, item in enumerate(previous, 1):
        key = _identity(item, source.project_id)
        if key:
            indexed[key].append(i)
            older_owners[key[:2]].add(key[2])
        else:
            before_complete = False
    matched, changes = set(), []
    for j, item in enumerate(issues, 1):
        key = _identity(item, source.project_id)
        owners = older_owners[key[:2]] if key else set()
        if key and indexed[key]:
            i = indexed[key].popleft()
            matched.add(i)
            state, reason = "persistent", ""
        elif not key or not before_complete or (owners and owners != {key[2]}):
            i, state, reason = None, "unknown", "原明细不完整或对象归属已改变"
        else:
            i, state, reason = None, "new", ""
        changes.append(dict(before=i, after=j, state=state, reason=reason))
    for i, item in enumerate(previous, 1):
        if i in matched:
            continue
        key = _identity(item, source.project_id)
        if not key or key[:3] not in active:
            reason = "对象已移出检查范围或原记录归属不明"
        elif not after_complete:
            reason = "本次明细未完整保留"
        elif not before_complete:
            reason = "原明细不完整，无法确认同一问题"
        else:
            reason = ""
        changes.append(dict(before=i, after=None, state="unknown" if reason else "gone", reason=reason))
    return dict(source_id=source.id, before_complete=before_complete, after_complete=after_complete, items=changes)
