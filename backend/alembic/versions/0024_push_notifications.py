"""Phone / desktop notifications (Web Push): devices table + per-notification push status

Revision ID: 0024_push_notifications
Revises: 0023_audit_trail
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from app.models.base import LongText, UTCDateTime

revision: str = "0024_push_notifications"
down_revision: Union[str, None] = "0023_audit_trail"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "push_subscriptions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("endpoint_hash", sa.Unicode(64), nullable=False),
        sa.Column("endpoint", LongText, nullable=False),
        sa.Column("p256dh", sa.Unicode(200), nullable=False),
        sa.Column("auth", sa.Unicode(100), nullable=False),
        sa.Column("device", sa.Unicode(160)),
        sa.Column("failures", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_sent_at", UTCDateTime()),
        sa.Column("created_at", UTCDateTime(), nullable=False),
        sa.UniqueConstraint("endpoint_hash", name="uq_push_endpoint"),
    )
    op.create_index("ix_push_subscriptions_user_id", "push_subscriptions", ["user_id"])
    with op.batch_alter_table("notifications") as b:
        b.add_column(sa.Column("push_status", sa.Unicode(10), nullable=True))
    op.create_index("ix_notifications_push_status", "notifications", ["push_status"])


def downgrade() -> None:
    op.drop_index("ix_notifications_push_status", "notifications")
    with op.batch_alter_table("notifications") as b:
        b.drop_column("push_status")
    op.drop_index("ix_push_subscriptions_user_id", "push_subscriptions")
    op.drop_table("push_subscriptions")
