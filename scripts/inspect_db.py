"""
Print a schema and row-count summary of the database in DATABASE_URL.
Aggregates only - no personal data - so it is safe to run against production.

    python scripts/inspect_db.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from sqlalchemy import create_engine, inspect, text  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402

from app.utils.safe_url import checked_database_url  # noqa: E402

url = checked_database_url(os.environ.get("DATABASE_URL"))
engine = create_engine(make_url(url))
print("connected to:", make_url(url).render_as_string(hide_password=True).split("@")[-1].split("/")[0].split(".")[0], "...")
insp = inspect(engine)
tables = sorted(insp.get_table_names())


def q(sql: str):
    with engine.connect() as c:
        return c.execute(text(sql)).fetchall()


print("alembic_version:", q("SELECT version_num FROM alembic_version")[0][0] if "alembic_version" in tables else "(none)")
print("tables:", ", ".join(tables))
print("role enum values:", [r[0] for r in q("SELECT unnest(enum_range(NULL::role))::text")] if q("SELECT 1 FROM pg_type WHERE typname='role'") else "(no role type)")

for t in ("users", "counsellors", "converts", "counsellee", "notification_logs", "notification_templates", "staff", "editions"):
    if t not in tables:
        continue
    cols = [c["name"] for c in insp.get_columns(t)]
    n = q(f"SELECT count(*) FROM {t}")[0][0]
    print(f"\n{t}: {n} rows; columns: {', '.join(cols)}")
    if "created_at" in cols and n:
        lo, hi = q(f"SELECT min(created_at), max(created_at) FROM {t}")[0]
        print(f"  created_at range: {lo:%Y-%m-%d} .. {hi:%Y-%m-%d}")
        by = q(f"SELECT extract(year from (created_at - interval '6 months'))::int AS ed, count(*) FROM {t} GROUP BY 1 ORDER BY 1")
        print("  would be tagged as edition:", {int(e): c for e, c in by})
    if "email" in cols and n:
        dup = q(f"SELECT count(*) FROM (SELECT lower(trim(email)) FROM {t} WHERE email IS NOT NULL GROUP BY 1 HAVING count(*) > 1) d")[0][0]
        blank = q(f"SELECT count(*) FROM {t} WHERE email IS NULL OR trim(email) = ''")[0][0]
        print(f"  emails duplicated (case-insensitive): {dup}; missing: {blank}")
    if "role" in cols and n:
        print("  roles:", dict(q(f"SELECT role::text, count(*) FROM {t} GROUP BY 1")))
    if t == "counsellors" and n:
        print("  active / with password:", q("SELECT count(*) FILTER (WHERE is_active), count(*) FILTER (WHERE password IS NOT NULL) FROM counsellors")[0])
    uniq = [u["name"] for u in insp.get_unique_constraints(t)]
    if uniq:
        print("  unique constraints:", uniq)

if {"users", "counsellors"} <= set(tables):
    both = q("SELECT count(*) FROM users u JOIN counsellors c ON lower(trim(u.email)) = lower(trim(c.email))")[0][0]
    print(f"\npeople in both users and counsellors: {both}")
