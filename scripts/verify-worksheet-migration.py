#!/usr/bin/env python3
"""在私有临时副本验证 0042 ⇄ 0043。源库只读，输出仅含汇总，不保留副本。

仓库根目录执行 backend/.venv/bin/python scripts/verify-worksheet-migration.py --source /path/to/autotest.db
"""
import argparse
from contextlib import chdir, closing
import hashlib
import json
import os
from pathlib import Path
import runpy
import sqlite3
import sys
import tempfile

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
TABLE = "review_worksheet"
ARCHIVE = "_atp_0043_review_worksheet_archive"
# 复用现有恢复演练的逐表行数与内容摘要，摘要本身也不打印。
fingerprint = runpy.run_path(str(ROOT / "scripts/verify-recovery.py"))["fingerprint"]


class VerificationError(Exception):
    """只传固定检查项名称，禁止附带 SQL、行数据、路径或底层异常信息。"""


def check(condition, step):
    if not condition:
        raise VerificationError(step)


def source_state(path):
    stat = path.stat()
    with path.open("rb") as stream:
        return stat.st_size, stat.st_mtime_ns, hashlib.file_digest(stream, "sha256").digest()


def readonly(path):
    db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    db.execute("PRAGMA query_only=ON")
    return closing(db)


def snapshot(db, version):
    check(db.execute("SELECT version_num FROM alembic_version").fetchall() == [(version,)], "revision")
    check(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)], "integrity_check")
    check(db.execute("PRAGMA foreign_key_check").fetchone() is None, "foreign_key_check")
    data = fingerprint(db)
    del data["alembic_version"]  # 迁移版本在上方独立检查。
    return data


def check_schema(db):
    columns = {row[1] for row in db.execute("PRAGMA table_info(review_worksheet)")}
    check(columns == {"id", "project_id", "title", "build", "environment", "owner", "preparation",
                      "cleanup", "items", "events", "revision", "created_at", "deleted_at"}, "columns")
    indexes = {row[1] for row in db.execute("PRAGMA index_list(review_worksheet)")}
    check({"ix_review_worksheet_project_id", "ix_review_worksheet_deleted_at"} <= indexes, "indexes")
    references = {row[2:5] for row in db.execute("PRAGMA foreign_key_list(review_worksheet)")}
    check(("project", "project_id", "id") in references, "worksheet_project_fk")


def add_synthetic(db):
    # 仅插入合成行，不用服务层创建，以便连审计表在内的全部原表都可逐项比对。
    db.execute("PRAGMA foreign_keys=ON")
    items = [{"id": 1, "label": "合成检查", "expected": "模拟结果"}]
    event = dict(item_id=1, status="passed", actual="模拟结果", evidence="合成-1",
                 reviewer="模拟复核人", created_at="2026-12-27T00:00:01")
    with db:
        inserted = db.execute("""
            INSERT INTO review_worksheet
            (project_id, title, build, environment, owner, preparation, cleanup, items, events, revision, created_at)
            SELECT id, '合成核验单', 'demo-1', '本机副本', '模拟测试员', '准备样本', '回查样本',
                   ?, ?, 2, '2026-12-27T00:00:00' FROM project WHERE status='active' ORDER BY id LIMIT 1
        """, (json.dumps(items), json.dumps([event])))
        check(inserted.rowcount == 1, "synthetic_insert")


def verify(source, folder):
    target = folder / "copy.db"
    state = source_state(source)
    with readonly(source) as original, closing(sqlite3.connect(target)) as copy:
        # 保持同一读快照，让 backup 包括 WAL 中已提交的行。
        original.execute("BEGIN")
        before = snapshot(original, "0042")
        check("project" in before and TABLE not in before and ARCHIVE not in before, "baseline_tables")
        original.backup(copy)
        check(snapshot(copy, "0042") == before, "backup_contents")

    # 在加载 app 前设置私有路径。工作目录为临时目录，不读取仓库内 .env。
    os.environ.update(ATP_DATABASE_URL=f"sqlite:///{target}", ATP_LLM_API_KEY="",
                      ATP_SECRET_KEY="synthetic-local-only", ATP_ALLOW_PRIVATE_NETWORKS="false")
    sys.path.insert(0, str(ROOT / "backend"))
    from alembic import command
    from alembic.config import Config
    from app.core.config import settings

    check(settings.database_url == f"sqlite:///{target}" and not target.samefile(source), "target_isolation")
    config = Config()
    config.set_main_option("script_location", str(ROOT / "backend/migrations"))
    command.upgrade(config, "0043")
    with closing(sqlite3.connect(target)) as copy:
        upgraded = snapshot(copy, "0043")
        check_schema(copy)
        check(upgraded.pop(TABLE)[0] == 0 and upgraded == before, "upgrade_contents")
        add_synthetic(copy)
        seeded = snapshot(copy, "0043")
        check(seeded[TABLE][0] == 1, "synthetic_count")
    command.downgrade(config, "0042")
    with readonly(target) as copy:
        check(snapshot(copy, "0042") == {**before, ARCHIVE: seeded[TABLE]}, "downgrade_contents")
    command.upgrade(config, "0043")
    with readonly(target) as copy:
        check_schema(copy)
        check(snapshot(copy, "0043") == seeded, "reupgrade_contents")
    check(source_state(source) == state, "source_file_changed_during_verification")
    return dict(revisions=["0042", "0043", "0042", "0043"], original_tables=len(before),
                original_rows=sum(row[0] for row in before.values()), original_contents_equal=True,
                integrity_ok=True, foreign_keys_ok=True, synthetic_preserved=True, source_file_unchanged=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path)
    args = parser.parse_args()
    try:
        source = args.source.resolve(strict=True)
        with tempfile.TemporaryDirectory(prefix="atp-worksheet-") as tmp, chdir(tmp):
            folder = Path(tmp).resolve()
            check(folder.stat().st_mode & 0o777 == 0o700, "private_directory")
            result = verify(source, folder)
        check(not folder.exists(), "temporary_cleanup")
    except Exception as exc:
        error = str(exc) if isinstance(exc, VerificationError) else type(exc).__name__
        print(json.dumps({"ok": False, "check": error}), file=sys.stderr)
        return 1
    print(json.dumps({"ok": True, "temporary_copy_removed": True, **result}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
