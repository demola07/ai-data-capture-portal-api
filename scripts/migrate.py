"""
Bring the database to the latest schema. Run on every start (dev and production).

The 2024-25 migrations don't replay on an empty database (production was built
from the models and stamped), so an empty database gets the 2025 schema built
directly and stamped at the last 2025 revision; then `alembic upgrade head`
applies everything from 2026 on. An existing database just runs the upgrade.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from sqlalchemy import inspect, text  # noqa: E402

from app.database import engine  # noqa: E402

LAST_2025_REVISION = "876ab23eb3c0"
ROOT = os.path.join(os.path.dirname(__file__), "..")


def main() -> None:
    cfg = Config(os.path.join(ROOT, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(ROOT, "alembic"))
    tables = set(inspect(engine).get_table_names())
    if not tables - {"alembic_version"}:
        from app import legacy_models_2025

        print("Empty database: building the 2025 baseline schema")
        with engine.begin() as conn:
            conn.execute(text("DO $$ BEGIN CREATE TYPE role AS ENUM ('user', 'admin', 'super-admin'); EXCEPTION WHEN duplicate_object THEN NULL; END $$;"))
        legacy_models_2025.Base.metadata.create_all(engine)
        command.stamp(cfg, LAST_2025_REVISION)
    command.upgrade(cfg, "head")


if __name__ == "__main__":
    main()
