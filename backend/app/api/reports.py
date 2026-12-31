"""需求覆盖、只读影响分析与人工核验单 API。"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.reports import candidate, ci_handoff, delivery, designs, regression_advice, regression_impact, service, triage, worksheet

reports_router = APIRouter(prefix="/api/reports")
reports_router.include_router(worksheet.router)
reports_router.include_router(delivery.router)
reports_router.include_router(triage.router)
reports_router.include_router(designs.router)
reports_router.include_router(regression_impact.router)
reports_router.include_router(regression_advice.router)
reports_router.include_router(ci_handoff.router)


@reports_router.get("/coverage")
def coverage_report(
    project_id: int | None = 0,
    document_id: int | None = None,
    module: str | None = None,
    db: Session = Depends(get_db),
):
    return service.coverage(db, project_id=project_id, document_id=document_id, module=module)


@reports_router.get("/requirements/{requirement_id}/trace")
def requirement_trace(requirement_id: int, limit: int = 10, db: Session = Depends(get_db)):
    result = service.requirement_trace(db, requirement_id, limit=min(max(1, limit), 50))
    if result is None:
        raise HTTPException(status_code=404, detail="需求不存在或已删除")
    return result


@reports_router.post("/candidate/freeze")
def freeze_candidate(scope: candidate.Scope, db: Session = Depends(get_db)):
    return candidate.freeze(db, scope)


@reports_router.post("/candidate/assess")
def assess_candidate(payload: candidate.Assessment, db: Session = Depends(get_db)):
    return candidate.assess(db, payload)
