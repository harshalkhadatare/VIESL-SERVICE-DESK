"""SLA: Pending Vendor also holds the SLA clock; office hours Mon–Sat 9:30–18:30 IST

Revision ID: 0020_sla_hold_vendor
Revises: 0019_upload_chunks
"""
from datetime import datetime, time, timezone
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from app.models.base import UTCDateTime

revision: str = "0020_sla_hold_vendor"
down_revision: Union[str, None] = "0019_upload_chunks"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(sa.text("UPDATE ticket_statuses SET pauses_sla = :t "
                       "WHERE code IN ('PENDING_EMPLOYEE', 'PENDING_VENDOR', 'PENDING_APPROVAL')").bindparams(
        sa.bindparam("t", True, type_=sa.Boolean())))
    # Tickets already waiting on a vendor: hold their clock from now on
    op.execute(sa.text("UPDATE sla_tracking SET paused_at = :now WHERE paused_at IS NULL AND ticket_id IN "
                       "(SELECT id FROM tickets WHERE status_code = 'PENDING_VENDOR')").bindparams(
        sa.bindparam("now", datetime.now(timezone.utc), type_=UTCDateTime())))
    op.execute(sa.text("UPDATE business_calendars SET work_start = :s, work_end = :e, working_days = '1111110', "
                       "timezone = 'Asia/Kolkata' WHERE is_default = :t").bindparams(
        sa.bindparam("s", time(9, 30), type_=sa.Time()), sa.bindparam("e", time(18, 30), type_=sa.Time()),
        sa.bindparam("t", True, type_=sa.Boolean())))


def downgrade() -> None:
    op.execute(sa.text("UPDATE ticket_statuses SET pauses_sla = :f WHERE code = 'PENDING_VENDOR'").bindparams(
        sa.bindparam("f", False, type_=sa.Boolean())))
