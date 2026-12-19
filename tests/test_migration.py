"""The 2026 migration: editions, edition backfill and the users + counsellors -> staff merge."""
from sqlalchemy import text


def rows(engine, sql):
    with engine.connect() as conn:
        return [dict(r._mapping) for r in conn.execute(text(sql))]


def test_editions_seeded_with_one_current(engine):
    eds = rows(engine, "SELECT year, number, theme, is_current FROM editions ORDER BY year")
    assert [e["year"] for e in eds] == list(range(2017, 2027))
    assert [e["number"] for e in eds] == list(range(1, 11))
    assert [e["theme"] for e in eds if e["is_current"]] == ["City Takers"]


def test_converts_tagged_with_the_retreat_they_follow(engine):
    got = {r["name"]: r["edition"] for r in rows(engine, "SELECT name, edition FROM converts")}
    assert got == {
        "Floodgates altar night": 2024,
        "Floodgates follow-up": 2024,
        "New Army altar night": 2025,
        "New Army follow-up": 2025,
        "City Takers outreach": 2026,
    }


def test_counsellees_tagged(engine):
    got = {r["name"]: r["edition"] for r in rows(engine, "SELECT name, edition FROM counsellee")}
    assert got == {"Floodgates counsellee": 2024, "New Army counsellee": 2025}


def test_staff_merged_from_users_and_counsellors(engine):
    staff = {r["email"]: r for r in rows(engine, "SELECT email, name, role::text AS role, status, password, years_of_experience, denomination, legacy_user_id, legacy_counsellor_id FROM staff WHERE legacy_user_id IS NOT NULL OR legacy_counsellor_id IS NOT NULL")}

    # every distinct email (case-insensitive) becomes exactly one lower-case staff row
    assert set(staff) == {"lead@ymr.test", "both@ymr.test", "desk@ymr.test", "active@ymr.test", "waiting@ymr.test", "dup@ymr.test"}

    assert staff["active@ymr.test"]["role"] == "admin" and staff["active@ymr.test"]["status"] == "active"
    assert staff["active@ymr.test"]["years_of_experience"] == 6 and staff["active@ymr.test"]["denomination"] == "RCCG"
    assert staff["waiting@ymr.test"]["status"] == "pending"

    # someone in both tables keeps the higher role and gets the user's password
    both = staff["both@ymr.test"]
    assert both["role"] == "super-admin"
    assert both["password"].startswith("$2b$12$userpassword")
    assert both["legacy_user_id"] == 2 and both["legacy_counsellor_id"] is not None

    # duplicate counsellor rows differing only by case collapse to the active one
    assert staff["dup@ymr.test"]["status"] == "active"
    assert staff["dup@ymr.test"]["password"] is not None

    assert staff["lead@ymr.test"]["role"] == "super-admin" and staff["lead@ymr.test"]["status"] == "active"


def test_staff_editions_from_join_date(engine):
    got = {r["email"]: r["edition"] for r in rows(engine, "SELECT s.email, e.edition FROM staff s JOIN staff_editions e ON e.staff_id = s.id")}
    assert got["lead@ymr.test"] == 2024
    assert got["desk@ymr.test"] == 2025


def test_legacy_tables_left_untouched(engine):
    assert rows(engine, "SELECT count(*) AS n FROM users")[0]["n"] == 3
    assert rows(engine, "SELECT count(*) AS n FROM counsellors")[0]["n"] == 5
