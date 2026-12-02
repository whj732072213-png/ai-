import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.core.backfill import backfill
from app.core.db import SessionLocal, init_db

if __name__ == "__main__":
    init_db()
    db = SessionLocal()
    try:
        print(backfill(db))
    finally:
        db.close()
