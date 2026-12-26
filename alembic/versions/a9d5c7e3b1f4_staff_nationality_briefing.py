"""staff: nationality, and whether they'll be at the counsellors' briefing

Revision ID: a9d5c7e3b1f4
Revises: c4e2a8d6f1b9
Create Date: 2026-12-26
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "a9d5c7e3b1f4"
down_revision: Union[str, None] = "c4e2a8d6f1b9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("staff", sa.Column("nationality", sa.String(), nullable=True))
    # Null means they were never asked, or their answer wasn't kept
    op.add_column("staff", sa.Column("attending_briefing", sa.Boolean(), nullable=True))


def downgrade() -> None:
    op.drop_column("staff", "attending_briefing")
    op.drop_column("staff", "nationality")
