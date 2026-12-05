"""Deletion notices get their own type ('Ticket deleted') instead of 'Status changed'

Revision ID: 0022_ticket_deleted_notice
Revises: 0021_pending_status
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0022_ticket_deleted_notice"
down_revision: Union[str, None] = "0021_pending_status"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(sa.text("UPDATE notifications SET event = 'ticket_deleted' "
                       "WHERE event = 'status_changed' AND title LIKE '% was deleted by %'"))


def downgrade() -> None:
    op.execute(sa.text("UPDATE notifications SET event = 'status_changed' WHERE event = 'ticket_deleted'"))
