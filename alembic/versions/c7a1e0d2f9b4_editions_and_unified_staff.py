"""editions and unified staff

Adds YMR editions and tags every convert and counsellee with one, and merges
the separate `users` and `counsellors` logins into a single `staff` table.

Edition backfill: a record belongs to the edition whose retreat it follows.
The retreat runs Dec 26-30, follow-up continues into the new year and
pre-event outreach starts months before, so a record's edition is the year of
(created_at - 6 months): Oct 2026 -> 2026, Dec 2026 -> 2026, Mar 2027 -> 2026.

The legacy `users` and `counsellors` tables are left untouched so this can be
rolled back; they are dropped in a later migration once staff is verified.

Revision ID: c7a1e0d2f9b4
Revises: 876ab23eb3c0
Create Date: 2026-12-19
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "c7a1e0d2f9b4"
down_revision: Union[str, None] = "876ab23eb3c0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

EDITIONS = [
    (2017, 1, "Fire for Needed Impact"),
    (2018, 2, "Explosive Exploits"),
    (2019, 3, "Fire to Take the City"),
    (2020, 4, "Go in This Thy Might"),
    (2021, 5, "Weapons of War"),
    (2022, 6, "Witnesses"),
    (2023, 7, "The Rain"),
    (2024, 8, "Floodgates"),
    (2025, 9, "The New Army"),
    (2026, 10, "City Takers"),
]

EDITION_OF = "extract(year from ({col} - interval '6 months'))::int"


def upgrade() -> None:
    # ---- editions --------------------------------------------------------
    op.create_table(
        "editions",
        sa.Column("year", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("number", sa.Integer(), nullable=False, unique=True),
        sa.Column("theme", sa.String(), nullable=False),
        sa.Column("starts_on", sa.Date(), nullable=False),
        sa.Column("ends_on", sa.Date(), nullable=False),
        sa.Column("venue", sa.String(), nullable=True),
        sa.Column("flyer_url", sa.String(), nullable=True),
        sa.Column("is_current", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("editions_one_current", "editions", ["is_current"], unique=True, postgresql_where=sa.text("is_current"))
    editions = sa.table(
        "editions",
        sa.column("year", sa.Integer),
        sa.column("number", sa.Integer),
        sa.column("theme", sa.String),
        sa.column("starts_on", sa.Date),
        sa.column("ends_on", sa.Date),
        sa.column("venue", sa.String),
        sa.column("is_current", sa.Boolean),
    )
    from datetime import date

    op.bulk_insert(
        editions,
        [
            {
                "year": y,
                "number": n,
                "theme": t,
                "starts_on": date(y, 12, 26),
                "ends_on": date(y, 12, 30),
                "venue": "Old Auditorium, Redemption City of God" if y == 2026 else "Redemption City",
                "is_current": y == 2026,
            }
            for y, n, t in EDITIONS
        ],
    )

    # ---- tag converts and counsellees with an edition ---------------------
    for table in ("converts", "counsellee"):
        op.add_column(table, sa.Column("edition", sa.Integer(), nullable=True))
        # Anything older than the first edition (shouldn't exist) is clamped to 2017
        op.execute(f"UPDATE {table} SET edition = GREATEST(2017, {EDITION_OF.format(col='created_at')})")
        op.alter_column(table, "edition", nullable=False)
        op.create_foreign_key(f"{table}_edition_fkey", table, "editions", ["edition"], ["year"])
        op.create_index(f"{table}_edition_created_idx", table, ["edition", sa.text("created_at DESC")])

    # ---- staff -------------------------------------------------------------
    role_enum = postgresql.ENUM("user", "admin", "super-admin", name="role", create_type=False)
    op.create_table(
        "staff",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("email", sa.String(), nullable=False, unique=True),
        sa.Column("password", sa.String(), nullable=True),
        sa.Column("phone_number", sa.String(), nullable=True),
        sa.Column("gender", sa.String(), nullable=True),
        sa.Column("role", role_enum, nullable=False, server_default="user"),
        sa.Column("status", sa.String(), nullable=False, server_default="pending"),
        sa.Column("country", sa.String(), nullable=True),
        sa.Column("state", sa.String(), nullable=True),
        sa.Column("date_of_birth", sa.String(), nullable=True),
        sa.Column("address", sa.String(), nullable=True),
        sa.Column("denomination", sa.String(), nullable=True),
        sa.Column("years_of_experience", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("has_certification", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("specialties", postgresql.ARRAY(sa.String()), nullable=False, server_default="{}"),
        sa.Column("will_attend", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("is_available_for_training", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("profile_image_url", sa.String(), nullable=True),
        sa.Column("certificates", sa.String(), nullable=True),
        sa.Column("setup_token_hash", sa.String(), nullable=True),
        sa.Column("setup_token_expires_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("token_version", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_active_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("legacy_user_id", sa.Integer(), nullable=True),
        sa.Column("legacy_counsellor_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("status IN ('pending', 'active', 'deactivated')", name="staff_status_check"),
        sa.CheckConstraint("email = lower(email)", name="staff_email_lowercase"),
    )
    op.create_table(
        "staff_editions",
        sa.Column("staff_id", sa.Integer(), sa.ForeignKey("staff.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("edition", sa.Integer(), sa.ForeignKey("editions.year"), primary_key=True),
    )

    # Counsellors first: they carry the profile fields.
    op.execute(
        """
        INSERT INTO staff (name, email, password, phone_number, gender, role, status, country, state,
                           date_of_birth, address, denomination, years_of_experience, has_certification,
                           will_attend, is_available_for_training, profile_image_url, certificates,
                           legacy_counsellor_id, created_at)
        SELECT DISTINCT ON (lower(trim(email)))
               COALESCE(NULLIF(trim(name), ''), split_part(email, '@', 1)), lower(trim(email)), password,
               phone_number, gender, role, CASE WHEN is_active THEN 'active' ELSE 'pending' END,
               country, state, date_of_birth, address, denomination, COALESCE(years_of_experience, 0),
               COALESCE(has_certification, false), COALESCE(will_attend_ymr, true),
               COALESCE(is_available_for_training, true), profile_image_url, certificates, id, created_at
        FROM counsellors
        WHERE email IS NOT NULL AND trim(email) <> ''
        ORDER BY lower(trim(email)), is_active DESC, created_at
        """
    )
    # Then portal-only users. Same email -> keep one person with the higher role
    # and fill a missing password. Roles are ranked explicitly rather than by enum
    # order, because production's `role` type has extra legacy values.
    op.execute(
        """
        INSERT INTO staff (name, email, password, role, status, legacy_user_id, created_at)
        SELECT DISTINCT ON (lower(trim(email)))
               split_part(email, '@', 1), lower(trim(email)), password, role, 'active', id, created_at
        FROM users
        WHERE email IS NOT NULL AND trim(email) <> ''
        ORDER BY lower(trim(email)), (CASE role::text WHEN 'super-admin' THEN 3 WHEN 'admin' THEN 2 ELSE 1 END) DESC, created_at
        ON CONFLICT (email) DO UPDATE
           SET role = CASE WHEN (CASE EXCLUDED.role::text WHEN 'super-admin' THEN 3 WHEN 'admin' THEN 2 ELSE 1 END) > (CASE staff.role::text WHEN 'super-admin' THEN 3 WHEN 'admin' THEN 2 ELSE 1 END) THEN EXCLUDED.role ELSE staff.role END,
               password = COALESCE(staff.password, EXCLUDED.password),
               status = CASE WHEN staff.status = 'pending' AND EXCLUDED.password IS NOT NULL THEN 'active' ELSE staff.status END,
               legacy_user_id = EXCLUDED.legacy_user_id
        """
    )
    op.execute(
        f"""
        INSERT INTO staff_editions (staff_id, edition)
        SELECT id, GREATEST(2017, {EDITION_OF.format(col='created_at')}) FROM staff
        ON CONFLICT DO NOTHING
        """
    )


def downgrade() -> None:
    op.drop_table("staff_editions")
    op.drop_table("staff")
    for table in ("converts", "counsellee"):
        op.drop_index(f"{table}_edition_created_idx", table_name=table)
        op.drop_constraint(f"{table}_edition_fkey", table, type_="foreignkey")
        op.drop_column(table, "edition")
    op.drop_index("editions_one_current", table_name="editions")
    op.drop_table("editions")
