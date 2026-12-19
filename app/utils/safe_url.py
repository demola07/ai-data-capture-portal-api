"""Validate a database URL without ever printing it (errors from URL parsing can echo the password)."""
import sys
from urllib.parse import urlsplit


def checked_database_url(value: str | None, name: str = "DATABASE_URL") -> str:
    if not value:
        sys.exit(f"{name} is not set")
    v = value.strip()
    if not (v.startswith("postgresql://") or v.startswith("postgres://")):
        hint = " (it looks like it includes a 'KEY=' prefix or quotes)" if "=" in v.split("://")[0] or v[:1] in "'\"" else ""
        sys.exit(f"{name} must be just the connection string, starting with postgresql://{hint}. Value not shown.")
    try:
        parts = urlsplit(v)
        if not parts.hostname or not parts.path.strip("/"):
            raise ValueError
    except ValueError:
        sys.exit(f"{name} is not a valid connection string. Value not shown.")
    return v.replace("postgres://", "postgresql://", 1)
