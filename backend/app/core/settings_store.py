from sqlalchemy import select

from app.core.db import SessionLocal
from app.models import PlatformSetting


def get_setting(key: str, default: str | None = None) -> str | None:
    with SessionLocal() as db:
        row = db.execute(select(PlatformSetting).where(PlatformSetting.key == key)).scalar_one_or_none()
    return row.value if row else default


def get_int_setting(key: str, default: int) -> int:
    value = get_setting(key)
    if value is None:
        return default
    try:
        return int(value)
    except ValueError:
        return default


def get_bool_setting(key: str, default: bool) -> bool:
    value = get_setting(key)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def set_setting(key: str, value: str) -> None:
    with SessionLocal() as db:
        row = db.execute(select(PlatformSetting).where(PlatformSetting.key == key)).scalar_one_or_none()
        if row is None:
            db.add(PlatformSetting(key=key, value=value))
        else:
            row.value = value
        db.commit()
