"""
Tests run against a real Postgres (see compose.dev.yml), never Neon:

    docker compose -f compose.dev.yml run --rm api pytest

The session fixture builds the test database as production looks today (the
2025 models, stamped at the last 2025 revision), inserts legacy rows, then runs
the 2026 migration. That exercises the real data migration.
"""
import os

TEST_DB = os.environ.get("TEST_DATABASE_URL")
if not TEST_DB:
    raise RuntimeError("Set TEST_DATABASE_URL (compose.dev.yml does). Tests refuse to run against any other database.")
if "neon.tech" in TEST_DB:
    raise RuntimeError("Refusing to run tests against Neon.")
os.environ["DATABASE_URL"] = TEST_DB
os.environ.setdefault("secret_key", "test-secret")
os.environ["ENV_FILE"] = "/dev/null"

import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402

LAST_2025_REVISION = "876ab23eb3c0"

# Legacy rows, as the 2024/2025 platform stored them
LEGACY_SQL = """
INSERT INTO users (id, email, password, role, created_at) VALUES
  (1, 'Lead@YMR.test', '$2b$12$legacyuserhashaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa', 'super-admin', '2024-12-01'),
  (2, 'both@ymr.test', '$2b$12$userpasswordbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb', 'super-admin', '2025-01-05'),
  (3, 'desk@ymr.test', '$2b$12$deskuserccccccccccccccccccccccccccccccccccccccccccccccc', 'user', '2025-12-20');

INSERT INTO counsellors (name, email, password, role, is_active, has_certification, will_attend_ymr,
                         is_available_for_training, years_of_experience, denomination, created_at) VALUES
  ('Active Counsellor', 'active@ymr.test', '$2b$12$activecounselloreeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee', 'admin', true, true, true, true, 6, 'RCCG', '2025-11-30'),
  ('Waiting Counsellor', 'waiting@ymr.test', NULL, 'user', false, false, true, true, 0, NULL, '2025-12-10'),
  ('Both Roles', 'BOTH@ymr.test', NULL, 'user', true, false, true, true, 2, NULL, '2024-12-20'),
  ('Dup Upper', 'Dup@YMR.test', NULL, 'user', false, false, true, true, 0, NULL, '2025-12-01'),
  ('Dup Lower', 'dup@ymr.test', '$2b$12$dupactiveffffffffffffffffffffffffffffffffffffffffffffff', 'user', true, false, true, true, 0, NULL, '2025-12-02');

INSERT INTO converts (name, availability_for_follow_up, created_at) VALUES
  ('Floodgates altar night', true, '2024-12-27 20:00+01'),
  ('Floodgates follow-up', true, '2025-02-10 10:00+01'),
  ('New Army altar night', true, '2025-12-28 21:00+01'),
  ('New Army follow-up', true, '2026-01-15 09:00+01'),
  ('City Takers outreach', true, '2026-11-01 12:00+01');

INSERT INTO counsellee (name, email, created_at) VALUES
  ('Floodgates counsellee', 'c1@example.com', '2024-12-29'),
  ('New Army counsellee', 'c2@example.com', '2025-12-27');
"""


def _alembic_cfg() -> Config:
    cfg = Config(os.path.join(os.path.dirname(__file__), "..", "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(os.path.dirname(__file__), "..", "alembic"))
    return cfg


@pytest.fixture(scope="session")
def engine():
    eng = create_engine(TEST_DB)
    with eng.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"))
    # Production was built from the models and stamped, not by replaying the
    # 2024-25 migrations (they don't replay cleanly), so build the same shape.
    # Its `role` type also carries the original upper-case values.
    from app import legacy_models_2025

    with eng.begin() as conn:
        conn.execute(text("CREATE TYPE role AS ENUM ('USER', 'ADMIN', 'SUPERADMIN', 'user', 'admin', 'super-admin')"))
    legacy_models_2025.Base.metadata.create_all(eng)
    cfg = _alembic_cfg()
    command.stamp(cfg, LAST_2025_REVISION)
    with eng.begin() as conn:
        conn.execute(text(LEGACY_SQL))
        conn.execute(text("SELECT setval(pg_get_serial_sequence('users','id'), (SELECT max(id) FROM users))"))
    command.upgrade(cfg, "head")
    yield eng
    eng.dispose()


@pytest.fixture()
def db(engine):
    from app.database import SessionLocal

    session = SessionLocal()
    yield session
    session.close()


@pytest.fixture()
def client(engine):
    from app.main import app
    from app.utils.rate_limit import login_limiter, public_form_limiter

    login_limiter.reset()
    public_form_limiter.reset()
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def make_staff(db):
    """Create a staff member directly and return (staff, password)."""
    import uuid

    from app import models, utils

    def _make(role: str = "user", status: str = "active", password: str | None = "correct-horse-battery"):
        s = models.Staff(
            name=f"Test {role}",
            email=f"{role}-{uuid.uuid4().hex[:8]}@ymrtest.org",
            password=utils.hash(password) if password else None,
            role=utils.Role(role),
            status=status,
        )
        s.editions = [models.StaffEdition(edition=2026)]
        db.add(s)
        db.commit()
        db.refresh(s)
        return s, password

    return _make


@pytest.fixture()
def login(client):
    def _login(email: str, password: str) -> dict:
        r = client.post("/api/login", data={"username": email, "password": password})
        assert r.status_code == 200, r.text
        return {"Authorization": f"Bearer {r.json()['access_token']}"}

    return _login
