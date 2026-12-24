"""capture uploads (who sent cards to the AI card reader, and how many)

Revision ID: f7d4b2c8e9a1
Revises: e5c3a9f1b7d2
Create Date: 2026-12-24
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "f7d4b2c8e9a1"
down_revision: Union[str, None] = "e5c3a9f1b7d2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "capture_uploads",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("edition", sa.Integer(), sa.ForeignKey("editions.year"), nullable=False),
        sa.Column("staff_id", sa.Integer(), sa.ForeignKey("staff.id", ondelete="SET NULL"), nullable=True),
        sa.Column("staff_name", sa.String(), nullable=False),
        sa.Column("batch", sa.String(64), nullable=True),
        sa.Column("activity_id", sa.Integer(), sa.ForeignKey("activity_log.id", ondelete="SET NULL"), nullable=True),
        sa.Column("cards", sa.Integer(), nullable=False),
        sa.Column("failed", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("model", sa.String(), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("ix_capture_uploads_edition", "capture_uploads", ["edition"])
    op.create_index("ix_capture_uploads_batch", "capture_uploads", ["batch"])


def downgrade() -> None:
    op.drop_index("ix_capture_uploads_batch", table_name="capture_uploads")
    op.drop_index("ix_capture_uploads_edition", table_name="capture_uploads")
    op.drop_table("capture_uploads")
