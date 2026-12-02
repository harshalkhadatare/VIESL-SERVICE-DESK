"""'Pending Change' becomes 'Pending' and holds the SLA clock like the other Pending statuses

Revision ID: 0021_pending_status
Revises: 0020_sla_hold_vendor
"""
from datetime import datetime, timezone
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from app.models.base import UTCDateTime

revision: str = "0021_pending_status"
down_revision: Union[str, None] = "0020_sla_hold_vendor"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(sa.text("UPDATE ticket_statuses SET name = 'Pending', pauses_sla = :t WHERE code = 'PENDING_CHANGE'")
               .bindparams(sa.bindparam("t", True, type_=sa.Boolean())))
    # Tickets already in this status: hold their clock from now on
    op.execute(sa.text("UPDATE sla_tracking SET paused_at = :now WHERE paused_at IS NULL AND ticket_id IN "
                       "(SELECT id FROM tickets WHERE status_code = 'PENDING_CHANGE')").bindparams(
        sa.bindparam("now", datetime.now(timezone.utc), type_=UTCDateTime())))


def downgrade() -> None:
    op.execute(sa.text("UPDATE ticket_statuses SET name = 'Pending Change', pauses_sla = :f "
                       "WHERE code = 'PENDING_CHANGE'").bindparams(sa.bindparam("f", False, type_=sa.Boolean())))
