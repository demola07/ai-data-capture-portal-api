"""counsellees: the counsellor's session report, and a person's own words for "Other" topics

Revision ID: c4e2a8d6f1b9
Revises: b3d9f1a7c2e6
Create Date: 2026-12-24
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "c4e2a8d6f1b9"
down_revision: Union[str, None] = "b3d9f1a7c2e6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("counsellee", sa.Column("topic_other", sa.String(), nullable=True))
    op.add_column("counsellee", sa.Column("session_report", sa.Text(), nullable=True))
    op.add_column("counsellee", sa.Column("report_updated_at", sa.TIMESTAMP(timezone=True), nullable=True))
    op.add_column("counsellee", sa.Column("report_by", sa.String(), nullable=True))


def downgrade() -> None:
    for col in ("report_by", "report_updated_at", "session_report", "topic_other"):
        op.drop_column("counsellee", col)
