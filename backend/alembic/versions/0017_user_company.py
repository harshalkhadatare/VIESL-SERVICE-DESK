"""users.company — which group company the person belongs to (Vision Infra / Bright Vision Infra / Global Infra)

Revision ID: 0017_user_company
Revises: 0016_restricted_tickets
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0017_user_company"
down_revision: Union[str, None] = "0016_restricted_tickets"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("users") as b:
        b.add_column(sa.Column("company", sa.Unicode(60), nullable=True))
        b.create_index("ix_users_company", ["company"])


def downgrade() -> None:
    with op.batch_alter_table("users") as b:
        b.drop_index("ix_users_company")
        b.drop_column("company")
