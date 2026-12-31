"""功能用例、接口用例的人工编辑与回滚共用快照格式。提交由调用方管理。"""
from sqlalchemy.orm import Session

from app.casegen import functional
from app.models import TestCase, TestCaseVersion

CASE_FIELDS = (
    "name", "request", "assertions", "level", "status", "review_reason",
    "case_type", "preconditions", "steps", "test_data", "expected_result", "module_name",
)


def snapshot(case: TestCase) -> dict:
    # 编辑和回滚必须保存同一组内容，否则回滚产生的版本无法再次还原功能用例。
    return {
        **{field: getattr(case, field) for field in CASE_FIELDS},
        "version": case.version,
    }


def save_manual_version(db: Session, case: TestCase, reason: str, *, recheck: bool) -> None:
    """调用前由各入口校验权限和具体差异；此处只处理内容修改后的共同动作。"""
    if recheck:
        functional.recheck_manual_expectation(db, case)
    case.manual_edited = True
    if case.status in ("approved", "rejected"):
        case.status = "draft"
        case.review_reason = "modified_after_approval"
    case.version = (case.version or 1) + 1
    db.flush()
    db.add(TestCaseVersion(
        case_id=case.id,
        version=case.version,
        snapshot=snapshot(case),
        change_source="manual",
        reason=reason or "manual edit",
    ))
