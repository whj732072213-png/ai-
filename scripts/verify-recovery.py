#!/usr/bin/env python3
"""Read-only SQLite recovery drill. Temporary backup and restore files are deleted on exit."""
import argparse
import hashlib
import json
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile


def fingerprint(db):
    tables = {}
    for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"):
        name = '"' + table.replace('"', '""') + '"'
        h = hashlib.sha256()
        count = 0
        for row in db.execute(f"SELECT * FROM {name} NOT INDEXED"):
            h.update(repr(row).encode("utf-8") + b"\n")
            count += 1
        tables[table] = (count, h.digest())
    return tables


def drill(source):
    with tempfile.TemporaryDirectory(prefix="autotest-recovery-") as tmp:
        directory = Path(tmp)
        with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            original = fingerprint(db)
            if "alembic_version" not in original or "test_case" not in original:
                raise ValueError("不是已迁移的平台数据库")
            with closing(sqlite3.connect(directory / "backup.db")) as backup:
                db.backup(backup)
        with closing(sqlite3.connect((directory / "backup.db").as_uri()+"?mode=ro", uri=True)) as backup:
            with closing(sqlite3.connect(directory / "restored.db")) as target:
                backup.backup(target)
        with closing(sqlite3.connect((directory / "restored.db").as_uri()+"?mode=ro", uri=True)) as restored:
            return {
                "tables": len(original),
                "rows": sum(t[0] for t in original.values()),
                "rows_match": original == fingerprint(restored),
                "integrity_ok": restored.execute("PRAGMA integrity_check").fetchall() == [("ok",)],
                "foreign_keys_ok": not restored.execute("PRAGMA foreign_key_check").fetchone(),
                "revision": [r[0] for r in restored.execute("SELECT version_num FROM alembic_version")],
            }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path(__file__).resolve().parents[1] / "backend/storage/autotest.db")
    try:
        result = drill(parser.parse_args().db)
    except (OSError, ValueError, sqlite3.Error) as exc:
        parser.error(f"恢复核对未完成（{type(exc).__name__}）")
    print(json.dumps(result))
    return 0 if all(result[k] for k in ("rows_match","integrity_ok","foreign_keys_ok","revision")) else 1


if __name__ == "__main__":
    raise SystemExit(main())
