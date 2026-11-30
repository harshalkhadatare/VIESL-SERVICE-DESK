"""Company full names: Vision Infra → Vision Infra Equipment Solutions Limited, Global Infra → GlobalInfra Equipment

Revision ID: 0018_company_full_names
Revises: 0017_user_company
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0018_company_full_names"
down_revision: Union[str, None] = "0017_user_company"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

RENAME = {"Vision Infra": "Vision Infra Equipment Solutions Limited", "Global Infra": "GlobalInfra Equipment"}


def upgrade() -> None:
    for old, new in RENAME.items():
        op.execute(sa.text("UPDATE users SET company = :new WHERE company = :old").bindparams(new=new, old=old))


def downgrade() -> None:
    for old, new in RENAME.items():
        op.execute(sa.text("UPDATE users SET company = :old WHERE company = :new").bindparams(new=new, old=old))
