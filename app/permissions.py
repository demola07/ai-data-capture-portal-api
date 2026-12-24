"""
What each role may do. Mirrors src/auth/permissions.ts in the portal so the
UI and the API agree.

  user        - read converts, capture/upload convert forms, and see, update and
                write session reports for the counsellees assigned to them
  admin       - read & write all records, analytics, notification history, exports
  super-admin - everything, including sending notifications and managing access
"""
from enum import Enum

from .utils.auth import Role


class Permission(str, Enum):
    CONVERTS_READ = "converts:read"
    CONVERTS_WRITE = "converts:write"
    CAPTURE_USE = "capture:use"
    COUNSELLEES_READ = "counsellees:read"
    COUNSELLEES_WRITE = "counsellees:write"
    COUNSELLEES_OWN = "counsellees:own"  # only those assigned to you
    TEAM_READ = "team:read"
    TEAM_WRITE = "team:write"
    ANALYTICS_READ = "analytics:read"
    NOTIFICATIONS_HISTORY = "notifications:history"
    NOTIFICATIONS_SEND = "notifications:send"
    TEMPLATES_WRITE = "templates:write"
    EXPORTS_USE = "exports:use"
    ACCESS_MANAGE = "access:manage"
    EDITIONS_MANAGE = "editions:manage"
    RECORDS_DELETE = "records:delete"
    ASSISTANT_USE = "assistant:use"  # Ask the data


_USER = {Permission.CONVERTS_READ, Permission.CAPTURE_USE, Permission.COUNSELLEES_OWN}
_ADMIN = _USER | {
    Permission.CONVERTS_WRITE,
    Permission.COUNSELLEES_READ,
    Permission.COUNSELLEES_WRITE,
    Permission.TEAM_READ,
    Permission.TEAM_WRITE,
    Permission.ANALYTICS_READ,
    Permission.NOTIFICATIONS_HISTORY,
    Permission.EXPORTS_USE,
    Permission.RECORDS_DELETE,
}
_SUPER = _ADMIN | {
    Permission.NOTIFICATIONS_SEND,
    Permission.TEMPLATES_WRITE,
    Permission.ACCESS_MANAGE,
    Permission.EDITIONS_MANAGE,
    Permission.ASSISTANT_USE,
}

ROLE_PERMISSIONS: dict[Role, frozenset[Permission]] = {
    Role.USER: frozenset(_USER),
    Role.ADMIN: frozenset(_ADMIN),
    Role.SUPERADMIN: frozenset(_SUPER),
}


def has_permission(role: Role | str | None, permission: Permission) -> bool:
    if role is None:
        return False
    try:
        return permission in ROLE_PERMISSIONS[Role(role)]
    except ValueError:
        return False
