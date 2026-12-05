"""audit_trail: a readable record of every action on tickets and tasks (who, date, time, what);
admin deletions are silent for the employee — remove the deletion notices they were sent

Revision ID: 0023_audit_trail
Revises: 0022_ticket_deleted_notice
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from app.models.base import LongText, UTCDateTime

revision: str = "0023_audit_trail"
down_revision: Union[str, None] = "0022_ticket_deleted_notice"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "audit_trail",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("occurred_at", UTCDateTime(), nullable=False),
        sa.Column("action_date", sa.Date(), nullable=False),
        sa.Column("action_time", sa.Time(), nullable=False),
        sa.Column("record_type", sa.Unicode(10), nullable=False),
        sa.Column("record_number", sa.Unicode(30), nullable=False),
        sa.Column("record_title", sa.Unicode(300)),
        sa.Column("action", sa.Unicode(60), nullable=False),
        sa.Column("details", LongText),
        sa.Column("done_by_name", sa.Unicode(200), nullable=False),
        sa.Column("done_by_employee_id", sa.Unicode(30)),
        sa.Column("created_by_name", sa.Unicode(200)),
        sa.Column("created_by_employee_id", sa.Unicode(30)),
        sa.Column("created_by_company", sa.Unicode(60)),
        sa.Column("snapshot", LongText),
    )
    op.create_index("ix_audit_trail_record", "audit_trail", ["record_number"])
    op.create_index("ix_audit_trail_when", "audit_trail", ["occurred_at"])
    # Employees must not see anything about tickets IT deleted
    op.execute(sa.text("DELETE FROM notifications WHERE title LIKE 'Your ticket % was deleted by %'"))


def downgrade() -> None:
    op.drop_index("ix_audit_trail_when", "audit_trail")
    op.drop_index("ix_audit_trail_record", "audit_trail")
    op.drop_table("audit_trail")
