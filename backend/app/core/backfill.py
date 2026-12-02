import re

from sqlalchemy.orm import Session

from app.core import fingerprint
from app.models import ApiSpec, TestCase, TestCaseVersion, TestPoint
from app.testpoint import mutation

_MISSING = re.compile(r"缺少必填字段\s+([a-zA-Z]+)\.(\S+)")
_TYPE = re.compile(r"字段\s+([a-zA-Z]+)\.(\S+)\s+类型错误")
_ENUM = re.compile(r"字段\s+([a-zA-Z]+)\.(\S+)\s+枚举越界")
_BOUNDARY = re.compile(r"字段\s+([a-zA-Z]+)\.(\S+)\s+(.+)$")


def _rule_fingerprint(point: TestPoint) -> str:
    owner = f"api_spec:{point.api_spec_id}"
    title = point.title or ""
    field_loc = ""
    field_name = ""
    mutation = ""
    if "正向主流程调用" in title:
        mutation = "none"
    elif "鉴权凭证缺失或为空" in title:
        mutation = "auth"
    elif _MISSING.search(title):
        match = _MISSING.search(title)
        field_loc, field_name, mutation = match.group(1), match.group(2), "missing"
    elif _TYPE.search(title):
        match = _TYPE.search(title)
        field_loc, field_name, mutation = match.group(1), match.group(2), "type"
    elif _ENUM.search(title):
        match = _ENUM.search(title)
        field_loc, field_name, mutation = match.group(1), match.group(2), "enum"
    elif _BOUNDARY.search(title):
        match = _BOUNDARY.search(title)
        field_loc, field_name = match.group(1), match.group(2)
        mutation = f"boundary:{match.group(3)}"
    if not mutation:
        return fingerprint.build(
            {"kind": "rule_legacy", "owner": owner, "title": fingerprint.normalize_title(title)}
        )
    return fingerprint.rule_key(
        owner=owner,
        category=point.category or mutation,
        field_loc=field_loc,
        field_name=field_name,
        mutation=mutation,
    )


def _point_fingerprint(db, point: TestPoint) -> str:
    owner = f"api_spec:{point.api_spec_id}"
    if point.source == "llm":
        return fingerprint.llm_key(owner=owner, category=point.category or "business", title=point.title or "")
    if point.source == "schemathesis":
        request = (point.extra or {}).get("request")
        api = db.get(ApiSpec, point.api_spec_id)
        if request is not None and api is not None:
            return fingerprint.fuzz_key(
                owner=owner,
                method=api.method,
                path_template=api.path,
                mutation_class=mutation.classify_request(api, request),
            )
    if point.source == "rule":
        return _rule_fingerprint(point)
    return fingerprint.build(
        {"kind": "fallback", "owner": owner, "title": fingerprint.normalize_title(point.title or "")}
    )


def _case_fingerprint(case: TestCase) -> str:
    return fingerprint.build(
        {
            "kind": "case",
            "point": case.test_point_id,
            "name": fingerprint.normalize_title(case.name or ""),
            "level": case.level or "",
        }
    )


def _case_snapshot(case: TestCase) -> dict:
    return {
        "name": case.name,
        "request": case.request,
        "assertions": case.assertions,
        "level": case.level,
        "status": case.status,
        "review_reason": case.review_reason,
        "version": case.version,
    }


def backfill(db: Session, dry_run: bool = False) -> dict:
    stats = {"points": 0, "cases": 0, "versions": 0}

    for point in db.query(TestPoint).all():
        changed = False
        if not point.fingerprint:
            point.fingerprint = _point_fingerprint(db, point)
            changed = True
        if point.batch_id is None:
            point.batch_id = 0
            changed = True
        if point.version is None:
            point.version = 1
            changed = True
        if point.locked is None:
            point.locked = False
            changed = True
        if point.manual_edited is None:
            point.manual_edited = False
            changed = True
        if point.stale is None:
            point.stale = False
            changed = True
        if point.evidence is None:
            point.evidence = []
            changed = True
        if changed:
            stats["points"] += 1

    for case in db.query(TestCase).all():
        changed = False
        if not case.fingerprint:
            case.fingerprint = _case_fingerprint(case)
            changed = True
        if case.batch_id is None:
            case.batch_id = 0
            changed = True
        if case.version is None:
            case.version = 1
            changed = True
        if case.locked is None:
            case.locked = False
            changed = True
        if case.manual_edited is None:
            case.manual_edited = False
            changed = True
        if case.stale is None:
            case.stale = False
            changed = True
        if case.evidence is None:
            case.evidence = []
            changed = True
        if changed:
            stats["cases"] += 1

        if not dry_run:
            exists = (
                db.query(TestCaseVersion)
                .filter(TestCaseVersion.case_id == case.id, TestCaseVersion.version == (case.version or 1))
                .first()
            )
            if exists is None:
                db.flush()
                db.add(
                    TestCaseVersion(
                        case_id=case.id,
                        version=case.version or 1,
                        snapshot=_case_snapshot(case),
                        change_source="legacy",
                        reason="backfill",
                    )
                )
                stats["versions"] += 1

    if dry_run:
        db.rollback()
    else:
        db.commit()
    return stats
