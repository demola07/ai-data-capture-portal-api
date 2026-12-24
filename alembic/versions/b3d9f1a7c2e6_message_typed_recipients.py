"""messages: recipients typed in (a phone or email not in the portal) have no person id

Revision ID: b3d9f1a7c2e6
Revises: a8e1c5d3f2b4
Create Date: 2026-12-24
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "b3d9f1a7c2e6"
down_revision: Union[str, None] = "a8e1c5d3f2b4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.alter_column("message_recipients", "person_id", existing_type=sa.Integer(), nullable=True)


def downgrade() -> None:
    op.execute("DELETE FROM message_recipients WHERE person_id IS NULL")
    op.alter_column("message_recipients", "person_id", existing_type=sa.Integer(), nullable=False)
