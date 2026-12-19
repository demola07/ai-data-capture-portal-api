"""
Tokens and the dependencies that protect routes.

Every route that needs a signed-in person depends on `get_current_user`
(returns an active Staff) or on `require(Permission.X)`, which also checks the
role. Roles and permissions live in app/permissions.py.
"""
import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from jose import JWTError, jwt
from sqlalchemy.orm import Session

from . import database, models
from .config import settings
from .permissions import Permission, has_permission

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/login")

SECRET_KEY = settings.secret_key
ALGORITHM = settings.algorithm
ACCESS_TOKEN_EXPIRE_MINUTES = settings.access_token_expire_minutes

_credentials_error = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED,
    detail="Could not validate credentials",
    headers={"WWW-Authenticate": "Bearer"},
)


def create_access_token(staff: models.Staff) -> tuple[str, datetime]:
    expires = datetime.now(timezone.utc) + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    claims = {
        "sub": str(staff.id),
        "role": staff.role.value if hasattr(staff.role, "value") else staff.role,
        "ver": staff.token_version,
        "exp": expires,
    }
    return jwt.encode(claims, SECRET_KEY, algorithm=ALGORITHM), expires


def _staff_from_token(token: str, db: Session) -> models.Staff:
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        staff_id = int(payload["sub"])
        version = int(payload.get("ver", -1))
    except (JWTError, KeyError, ValueError, TypeError):
        raise _credentials_error from None

    staff = db.get(models.Staff, staff_id)
    # Role changes, deactivation and password changes take effect immediately:
    # the role is always read from the database, and old tokens stop working
    # when token_version is bumped.
    if staff is None or staff.status != "active" or staff.token_version != version:
        raise _credentials_error
    return staff


def get_current_user(token: str = Depends(oauth2_scheme), db: Session = Depends(database.get_db)) -> models.Staff:
    return _staff_from_token(token, db)


def get_current_user_if_available(request: Request, db: Session = Depends(database.get_db)) -> Optional[models.Staff]:
    header = request.headers.get("Authorization", "")
    if not header.startswith("Bearer "):
        return None
    try:
        return _staff_from_token(header[len("Bearer ") :], db)
    except HTTPException:
        return None


def require(permission: Permission):
    """Route dependency: the signed-in person must hold `permission`."""

    def dependency(current_user: models.Staff = Depends(get_current_user)) -> models.Staff:
        if not has_permission(current_user.role, permission):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Your role doesn't allow this action")
        return current_user

    return dependency


# ---- one-time setup links ---------------------------------------------------


def hash_setup_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_setup_token(hours: int | None = None) -> tuple[str, str, datetime]:
    """Returns (token to send to the person, hash to store, expiry)."""
    token = secrets.token_urlsafe(32)
    ttl = hours if hours is not None else settings.SETUP_LINK_TTL_HOURS
    return token, hash_setup_token(token), datetime.now(timezone.utc) + timedelta(hours=ttl)
