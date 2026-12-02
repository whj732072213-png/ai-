"""document content hash non-unique

Revision ID: 0007
Revises: 0006
Create Date: 2026-11-26

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0007'
down_revision: Union[str, Sequence[str], None] = '0006'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "sqlite":
        return
    bind.execute(sa.text("PRAGMA foreign_keys=OFF"))
    bind.execute(
        sa.text(
            """
            CREATE TABLE document_new (
                id INTEGER NOT NULL PRIMARY KEY,
                name VARCHAR(255) NOT NULL,
                fmt VARCHAR(32) NOT NULL,
                content_hash VARCHAR(64) NOT NULL,
                raw TEXT NOT NULL,
                diagnosis_report JSON NOT NULL,
                doc_type VARCHAR(32),
                source_filename VARCHAR(512),
                size_bytes INTEGER,
                meta JSON,
                version INTEGER,
                project_id INTEGER,
                deleted_at DATETIME,
                created_at DATETIME NOT NULL
            )
            """
        )
    )
    bind.execute(
        sa.text(
            """
            INSERT INTO document_new
            SELECT id, name, fmt, content_hash, raw, diagnosis_report, doc_type,
                   source_filename, size_bytes, meta, version, project_id, deleted_at, created_at
            FROM document
            """
        )
    )
    bind.execute(sa.text("DROP TABLE document"))
    bind.execute(sa.text("ALTER TABLE document_new RENAME TO document"))
    bind.execute(sa.text("CREATE INDEX ix_document_content_hash ON document (content_hash)"))
    bind.execute(sa.text("CREATE INDEX ix_document_doc_type ON document (doc_type)"))
    bind.execute(sa.text("CREATE INDEX ix_document_project_id ON document (project_id)"))
    bind.execute(sa.text("CREATE INDEX ix_document_deleted_at ON document (deleted_at)"))
    bind.execute(sa.text("PRAGMA foreign_keys=ON"))


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "sqlite":
        return
    bind.execute(sa.text("PRAGMA foreign_keys=OFF"))
    bind.execute(
        sa.text(
            """
            CREATE TABLE document_old (
                id INTEGER NOT NULL PRIMARY KEY,
                name VARCHAR(255) NOT NULL,
                fmt VARCHAR(32) NOT NULL,
                content_hash VARCHAR(64) NOT NULL UNIQUE,
                raw TEXT NOT NULL,
                diagnosis_report JSON NOT NULL,
                doc_type VARCHAR(32),
                source_filename VARCHAR(512),
                size_bytes INTEGER,
                meta JSON,
                version INTEGER,
                project_id INTEGER,
                deleted_at DATETIME,
                created_at DATETIME NOT NULL
            )
            """
        )
    )
    bind.execute(
        sa.text(
            """
            INSERT INTO document_old
            SELECT id, name, fmt, content_hash, raw, diagnosis_report, doc_type,
                   source_filename, size_bytes, meta, version, project_id, deleted_at, created_at
            FROM document
            """
        )
    )
    bind.execute(sa.text("DROP TABLE document"))
    bind.execute(sa.text("ALTER TABLE document_old RENAME TO document"))
    bind.execute(sa.text("CREATE INDEX ix_document_content_hash ON document (content_hash)"))
    bind.execute(sa.text("CREATE INDEX ix_document_doc_type ON document (doc_type)"))
    bind.execute(sa.text("CREATE INDEX ix_document_project_id ON document (project_id)"))
    bind.execute(sa.text("CREATE INDEX ix_document_deleted_at ON document (deleted_at)"))
    bind.execute(sa.text("PRAGMA foreign_keys=ON"))
