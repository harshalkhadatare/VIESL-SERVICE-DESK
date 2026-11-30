"""upload_chunks — files over 3 MB are uploaded in pieces (the host refuses requests over 4.5 MB)

Revision ID: 0019_upload_chunks
Revises: 0018_company_full_names
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mssql

import app.models.base

revision: str = "0019_upload_chunks"
down_revision: Union[str, None] = "0018_company_full_names"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "upload_chunks",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("upload_id", sa.Unicode(32), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("idx", sa.Integer(), nullable=False),
        sa.Column("data", sa.LargeBinary().with_variant(mssql.VARBINARY("max"), "mssql"), nullable=False),
        sa.Column("created_at", app.models.base.UTCDateTime(), nullable=False),
        sa.UniqueConstraint("upload_id", "idx", name="uq_upload_chunk"),
    )
    op.create_index("ix_upload_chunks_upload_id", "upload_chunks", ["upload_id"])


def downgrade() -> None:
    op.drop_index("ix_upload_chunks_upload_id", "upload_chunks")
    op.drop_table("upload_chunks")
