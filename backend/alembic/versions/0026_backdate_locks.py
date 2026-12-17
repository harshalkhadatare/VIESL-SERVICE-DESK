"""ERP back-date locks opened on approval (GM), with a deadline that skips Sundays and 10 AM reminders

Revision ID: 0026_backdate_locks
Revises: 0025_resolution_type
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from app.models.base import UTCDateTime

revision: str = "0026_backdate_locks"
down_revision: Union[str, None] = "0025_resolution_type"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "backdate_locks",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("ticket_id", sa.Integer, sa.ForeignKey("tickets.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("desk", sa.Unicode(10), nullable=False),             # whose admins are reminded: it | erp
        sa.Column("days", sa.Integer, nullable=True),                  # working days given (None = an exact date)
        sa.Column("until", sa.Date, nullable=False),                   # the day the lock must be closed
        sa.Column("approved_by", sa.Unicode(120), nullable=True),
        sa.Column("note", sa.Unicode(300), nullable=True),
        sa.Column("opened_by", sa.Integer, sa.ForeignKey("users.id"), nullable=True),
        sa.Column("opened_at", UTCDateTime(), nullable=False),
        sa.Column("closed_by", sa.Integer, sa.ForeignKey("users.id"), nullable=True),
        sa.Column("closed_at", UTCDateTime(), nullable=True),
        sa.Column("user_reminded_at", UTCDateTime(), nullable=True),
        sa.Column("admin_reminded_on", sa.Date, nullable=True),
        sa.Column("admin_reminders", sa.Integer, nullable=False, server_default="0"),
    )
    op.create_index("ix_backdate_locks_open", "backdate_locks", ["closed_at", "until"])


def downgrade() -> None:
    op.drop_index("ix_backdate_locks_open", table_name="backdate_locks")
    op.drop_table("backdate_locks")
