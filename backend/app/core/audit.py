from sqlalchemy.orm import Session

from app.models import ReviewRecord


def record(
    db: Session,
    *,
    target_type: str,
    target_id: int,
    action: str,
    before=None,
    after=None,
    reviewer: str = "system",
    reason: str = "",
) -> None:
    db.add(
        ReviewRecord(
            target_type=target_type,
            target_id=target_id,
            action=action,
            before=before or {},
            after=after or {},
            reviewer=reviewer,
            reason=reason,
        )
    )
