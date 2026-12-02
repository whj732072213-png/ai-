import os
from pathlib import Path

from sqlalchemy import create_engine, event, inspect, select
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.core.config import settings

BACKEND_ROOT = Path(__file__).resolve().parents[2]
BASELINE_REVISION = "0001"


class Base(DeclarativeBase):
    pass


def _make_engine():
    url = settings.database_url
    kwargs = {"future": True}
    if url.startswith("sqlite"):
        if url.startswith("sqlite:///") and not url.startswith("sqlite:////"):
            os.makedirs(BACKEND_ROOT / "storage", exist_ok=True)
        # 后台 AI 任务线程与请求线程并发写库，busy_timeout 给足等待窗口避免 database is locked
        kwargs["connect_args"] = {"check_same_thread": False, "timeout": 30}
    return create_engine(url, **kwargs)


engine = _make_engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True, expire_on_commit=False)


def configure_sqlite_engine(target_engine) -> None:
    """给 SQLite 连接设置 WAL 与 busy_timeout。

    后台 AI 任务线程与请求线程并发写库，WAL 让读写不互相阻塞，
    busy_timeout 给足等待窗口，避免偶发 database is locked。
    """

    @event.listens_for(target_engine, "connect")
    def _on_connect(dbapi_connection, connection_record):  # noqa: ANN001
        try:
            cursor = dbapi_connection.cursor()
            # 先设 busy_timeout 再切 WAL：切换 WAL 需要短暂的排他锁，等待窗口要先就位
            cursor.execute("PRAGMA busy_timeout=30000")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA synchronous=NORMAL")
            cursor.close()
        except Exception:  # noqa: BLE001
            # 内存库 / 只读文件系统等不支持 WAL，退回默认行为
            pass


configure_sqlite_engine(engine)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def release_content_hash(db, content_hash: str) -> None:
    from app.models import Document

    # 迁移 0007 后 content_hash 可重复：释放全部软删重复，避免唯一语义残留
    duplicates = (
        db.execute(
            select(Document).where(
                Document.content_hash == content_hash,
                Document.deleted_at.isnot(None),
            )
        )
        .scalars()
        .all()
    )
    for duplicate in duplicates:
        duplicate.content_hash = f"deleted:{duplicate.id}:{content_hash}"
    if duplicates:
        db.flush()


def _alembic_config():
    from alembic.config import Config

    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_ROOT / "migrations"))
    return config


def harden_secret_file() -> None:
    """收紧 .env 权限：仅当当前权限过宽时收窄到 600，避免同机其他用户读取密钥。"""
    env_path = BACKEND_ROOT / ".env"
    try:
        if not env_path.exists():
            return
        mode = env_path.stat().st_mode & 0o777
        if mode & 0o077:
            env_path.chmod(0o600)
    except OSError:
        pass


def init_db():
    from alembic import command

    from app import models  # noqa: F401

    harden_secret_file()
    config = _alembic_config()
    tables = inspect(engine).get_table_names()
    if tables and "alembic_version" not in tables:
        command.stamp(config, BASELINE_REVISION)
    command.upgrade(config, "head")
