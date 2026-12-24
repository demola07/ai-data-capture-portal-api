"""
Checks that the Termii email and SMS set-up works, from the live server.
Super admins only (notifications:send); every test is in the activity log.
"""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from .. import models, oauth2
from ..config import settings
from ..database import get_db
from ..permissions import Permission
from ..services import termii
from ..services.records import log_activity
from ..utils.rate_limit import RateLimiter

router = APIRouter(tags=["Notifications"])
test_limiter = RateLimiter(limit=10, window_seconds=60 * 60)  # per super admin

TEST_SMS = "YMR Counselling: this is a test message from the staff portal. No reply needed."


class NotificationTestIn(BaseModel):
    channel: Literal["email", "sms"]
    to: str = Field(min_length=3, max_length=254)


class NotificationTestOut(BaseModel):
    status: str
    message_id: str


def _masked(channel: str, to: str) -> str:
    if channel == "email":
        name, _, domain = to.partition("@")
        return f"{name[:2]}…@{domain}"
    digits = termii.normalize_phone(to) or to
    return f"…{digits[-4:]}"


@router.post("/notifications/test", response_model=NotificationTestOut)
def send_test(
    body: NotificationTestIn,
    request: Request,
    db: Session = Depends(get_db),
    current_user: models.Staff = Depends(oauth2.require(Permission.NOTIFICATIONS_SEND)),
):
    test_limiter.check(f"test:{current_user.id}")
    to = body.to.strip()
    if body.channel == "sms":
        if not termii.sms_configured():
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "SMS isn't set up yet (Termii API key or sender ID missing).")
        if termii.normalize_phone(to) is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "That doesn't look like a phone number.")
        message_id = termii.send_sms(to, TEST_SMS, "test SMS")
    else:
        if "@" not in to or "." not in to.partition("@")[2]:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "That doesn't look like an email address.")
        template = settings.TERMII_TEMPLATE_APPROVAL
        if not termii.email_configured(template):
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Email isn't set up yet (Termii API key, email configuration or template missing).")
        first = (current_user.name or "").split()[0] if (current_user.name or "").split() else "there"
        message_id = termii.send_template_email(
            to,
            "Test email from the YMR Counselling portal",
            template,
            {"first_name": first, "link": f"{settings.PUBLIC_SITE_URL.rstrip('/')}/login"},
            "test email",
        )
    if message_id is None:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "Termii didn't accept the message. The server log has Termii's reason.")
    log_activity(db, current_user, "notify", f"sent a test {body.channel} to", _masked(body.channel, to))
    db.commit()
    return NotificationTestOut(status="sent", message_id=message_id)
