"""ERP-IT resolutions: what kind of fix it was (ERP Issue / Deletion / Master Data)

Revision ID: 0025_resolution_type
Revises: 0024_push_notifications
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0025_resolution_type"
down_revision: Union[str, None] = "0024_push_notifications"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("tickets") as b:
        b.add_column(sa.Column("resolution_type", sa.Unicode(20), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("tickets") as b:
        b.drop_column("resolution_type")
