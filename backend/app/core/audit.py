from datetime import date, datetime

from sqlalchemy.orm import Session

from app.models import ReviewRecord


def _json_safe(value):
    """审计快照落 JSON 列前递归转安全值：datetime/date → ISO 字符串。

    SQLAlchemy JSON 列默认用 json.dumps 序列化，datetime 会抛 TypeError
    （DEF-1：需求单条复核 manual-review 500）。任何 brief 函数（现在与未来）
    带 datetime 字段都能安全落库，不改变对外 JSON 响应语义（ISO 字符串）。
    """
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, dict):
        return {k: _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    return value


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
            before=_json_safe(before) if before else {},
            after=_json_safe(after) if after else {},
            reviewer=reviewer,
            reason=reason,
        )
    )
