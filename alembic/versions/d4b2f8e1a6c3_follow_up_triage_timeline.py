"""follow-up, triage, timeline and activity

- converts: follow-up status, assigned counsellor, last contact, source
- counsellee: case reference, AI topics/urgency, status, assignment, session time;
  the unique constraint on email is dropped (people come back in later years)
- timeline_entries, activity_log, export_log

Existing counsellees marked attended_to become `resolved`, the rest `pending`.
Every existing counsellee gets a reference like 25NA-01F3 (year, theme, id).

Revision ID: d4b2f8e1a6c3
Revises: c7a1e0d2f9b4
Create Date: 2026-12-19
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "d4b2f8e1a6c3"
down_revision: Union[str, None] = "c7a1e0d2f9b4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

FOLLOW_UP = "('new', 'contacted', 'connected', 'discipled', 'unreachable')"
COUNSELLEE_STATUS = "('pending', 'assigned', 'in-session', 'follow-up', 'resolved')"
SOURCES = "('form-upload', 'web-form', 'manual', 'import')"


def upgrade() -> None:
    # ---- converts -----------------------------------------------------------
    op.add_column("converts", sa.Column("follow_up_status", sa.String(), nullable=False, server_default="new"))
    op.add_column("converts", sa.Column("assigned_to", sa.Integer(), sa.ForeignKey("staff.id", ondelete="SET NULL"), nullable=True))
    op.add_column("converts", sa.Column("last_contacted_at", sa.TIMESTAMP(timezone=True), nullable=True))
    op.add_column("converts", sa.Column("source", sa.String(), nullable=False, server_default="import"))
    op.add_column("converts", sa.Column("form_image_url", sa.String(), nullable=True))
    op.create_check_constraint("converts_follow_up_status_check", "converts", f"follow_up_status IN {FOLLOW_UP}")
    op.create_check_constraint("converts_source_check", "converts", f"source IN {SOURCES}")
    op.create_index("converts_assigned_to_idx", "converts", ["assigned_to"])
    op.create_index("converts_edition_status_idx", "converts", ["edition", "follow_up_status"])

    # ---- counsellee -------------------------------------------------------------
    op.execute("ALTER TABLE counsellee DROP CONSTRAINT IF EXISTS counsellee_email_key")
    op.add_column("counsellee", sa.Column("reference", sa.String(), nullable=True))
    op.add_column("counsellee", sa.Column("topics", postgresql.ARRAY(sa.String()), nullable=False, server_default="{}"))
    op.add_column("counsellee", sa.Column("urgency", sa.String(), nullable=False, server_default="low"))
    op.add_column("counsellee", sa.Column("preferred_mode", sa.String(), nullable=True))
    op.add_column("counsellee", sa.Column("status", sa.String(), nullable=False, server_default="pending"))
    op.add_column("counsellee", sa.Column("assigned_to", sa.Integer(), sa.ForeignKey("staff.id", ondelete="SET NULL"), nullable=True))
    op.add_column("counsellee", sa.Column("session_at", sa.TIMESTAMP(timezone=True), nullable=True))
    op.add_column("counsellee", sa.Column("source", sa.String(), nullable=False, server_default="import"))
    op.execute("UPDATE counsellee SET status = 'resolved' WHERE attended_to IS TRUE")
    op.execute(
        """
        UPDATE counsellee SET reference =
            right(edition::text, 2)
            || CASE edition WHEN 2024 THEN 'FG' WHEN 2025 THEN 'NA' WHEN 2026 THEN 'CT' ELSE 'YM' END
            || '-' || lpad(upper(to_hex(id)), 4, '0')
        """
    )
    op.alter_column("counsellee", "reference", nullable=False)
    op.create_unique_constraint("counsellee_reference_key", "counsellee", ["reference"])
    op.create_check_constraint("counsellee_status_check", "counsellee", f"status IN {COUNSELLEE_STATUS}")
    op.create_check_constraint("counsellee_urgency_check", "counsellee", "urgency IN ('low', 'medium', 'high')")
    op.create_check_constraint("counsellee_source_check", "counsellee", f"source IN {SOURCES}")
    op.create_index("counsellee_assigned_to_idx", "counsellee", ["assigned_to"])
    op.create_index("counsellee_edition_triage_idx", "counsellee", ["edition", "status", "urgency"])

    # ---- timeline, activity, exports --------------------------------------------
    op.create_table(
        "timeline_entries",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("convert_id", sa.Integer(), sa.ForeignKey("converts.id", ondelete="CASCADE"), nullable=True),
        sa.Column("counsellee_id", sa.Integer(), sa.ForeignKey("counsellee.id", ondelete="CASCADE"), nullable=True),
        sa.Column("staff_id", sa.Integer(), sa.ForeignKey("staff.id", ondelete="SET NULL"), nullable=True),
        sa.Column("author", sa.String(), nullable=False),
        sa.Column("type", sa.String(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("(convert_id IS NULL) <> (counsellee_id IS NULL)", name="timeline_one_subject"),
        sa.CheckConstraint("type IN ('note', 'call', 'sms', 'email', 'whatsapp', 'status', 'assignment', 'created')", name="timeline_type_check"),
    )
    op.create_index("timeline_convert_idx", "timeline_entries", ["convert_id"])
    op.create_index("timeline_counsellee_idx", "timeline_entries", ["counsellee_id"])

    op.create_table(
        "activity_log",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("edition", sa.Integer(), sa.ForeignKey("editions.year"), nullable=True),
        sa.Column("staff_id", sa.Integer(), sa.ForeignKey("staff.id", ondelete="SET NULL"), nullable=True),
        sa.Column("actor", sa.String(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("action", sa.String(), nullable=False),
        sa.Column("target", sa.String(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("activity_log_created_idx", "activity_log", [sa.text("created_at DESC")])

    op.create_table(
        "export_log",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("staff_id", sa.Integer(), sa.ForeignKey("staff.id", ondelete="SET NULL"), nullable=True),
        sa.Column("actor", sa.String(), nullable=False),
        sa.Column("dataset", sa.String(), nullable=False),
        sa.Column("editions", postgresql.ARRAY(sa.Integer()), nullable=False, server_default="{}"),
        sa.Column("format", sa.String(), nullable=False),
        sa.Column("row_count", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
    )


def downgrade() -> None:
    op.drop_table("export_log")
    op.drop_index("activity_log_created_idx", table_name="activity_log")
    op.drop_table("activity_log")
    op.drop_table("timeline_entries")
    for name in ("counsellee_edition_triage_idx", "counsellee_assigned_to_idx"):
        op.drop_index(name, table_name="counsellee")
    for name in ("counsellee_source_check", "counsellee_urgency_check", "counsellee_status_check", "counsellee_reference_key"):
        op.drop_constraint(name, "counsellee")
    for col in ("source", "session_at", "assigned_to", "status", "preferred_mode", "urgency", "topics", "reference"):
        op.drop_column("counsellee", col)
    # Not restored: the old unique constraint on counsellee.email (duplicates may exist by now)
    for name in ("converts_edition_status_idx", "converts_assigned_to_idx"):
        op.drop_index(name, table_name="converts")
    for name in ("converts_source_check", "converts_follow_up_status_check"):
        op.drop_constraint(name, "converts")
    for col in ("form_image_url", "source", "last_contacted_at", "assigned_to", "follow_up_status"):
        op.drop_column("converts", col)
