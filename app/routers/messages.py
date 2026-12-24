"""Email and SMS from the portal to converts, counsellees and the team.

Super admins pick who gets it (groups narrowed by filters, and people picked by name), preview
the count, send themselves a test, then send. Admins can see the history. Sending happens after
the request returns; the history shows progress and each person's result.
"""
from datetime import datetime, timezone
from typing import Literal, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models, oauth2
from ..config import settings
from ..database import get_db
from ..permissions import Permission
from ..services import messaging, termii
from ..services.records import log_activity
from ..utils.rate_limit import RateLimiter
from .records import _edition

router = APIRouter(prefix="/messages", tags=["Messages"])
send_limiter = RateLimiter(limit=30, window_seconds=60 * 60)  # per super admin: sends and tests

NOT_READY = {
    "sms": "SMS isn't set up yet (Termii API key or sender ID missing).",
    "email": "Email isn't set up yet: the message template's id from Termii hasn't been stored (TERMII_TEMPLATE_MESSAGE).",
}


class Content(BaseModel):
    channel: messaging.Channel
    subject: Optional[str] = Field(None, max_length=150)
    heading: Optional[str] = Field(None, max_length=150)
    message: str = Field(min_length=1)

    @model_validator(mode="after")
    def check(self):
        self.message = messaging.tidy(self.message)
        if not self.message:
            raise ValueError("Write a message first")
        if self.channel == "sms" and len(self.message) > messaging.SMS_MAX:
            raise ValueError(f"An SMS can be at most {messaging.SMS_MAX} characters (six texts)")
        if self.channel == "email":
            if len(self.message) > messaging.EMAIL_MAX:
                raise ValueError(f"Keep the email under {messaging.EMAIL_MAX} characters")
            if not (self.subject or "").strip():
                raise ValueError("An email needs a subject")
        return self


class PreviewIn(BaseModel):
    channel: messaging.Channel
    audience: messaging.Audience


class SendIn(Content):
    audience: messaging.Audience


def _ready(channel: str) -> None:
    if not messaging.channel_ready(channel):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, NOT_READY[channel])


def _batch_out(b: models.MessageBatch) -> dict:
    return {
        "id": b.id, "edition": b.edition, "channel": b.channel, "subject": b.subject, "heading": b.heading, "message": b.body,
        "audience_label": b.audience_label, "status": b.status, "total": b.total, "sent": b.sent, "failed": b.failed,
        "pending": max(0, b.total - b.sent - b.failed), "created_by": b.created_by_name, "created_at": b.created_at, "finished_at": b.finished_at,
    }


@router.get("/options")
def message_options(edition: Optional[int] = Query(None), db: Session = Depends(get_db), _: models.Staff = Depends(oauth2.require(Permission.NOTIFICATIONS_SEND))):
    """The groups, their filters and the values that exist this edition (with counts), and what's set up."""
    year = _edition(db, edition)
    return {
        "edition": year,
        "groups": messaging.options(db, year),
        "channels": {c: {"ready": messaging.channel_ready(c), "reason": None if messaging.channel_ready(c) else NOT_READY[c]} for c in ("sms", "email")},
        "balance": termii.balance(),
        "contact": {"phones": settings.MESSAGE_CONTACT_PHONES, "email": settings.MESSAGE_CONTACT_EMAIL},
    }


@router.post("/preview")
def preview(body: PreviewIn, db: Session = Depends(get_db), _: models.Staff = Depends(oauth2.require(Permission.NOTIFICATIONS_SEND))):
    """How many people the audience reaches on this channel, before anything is sent."""
    body.audience.edition = _edition(db, body.audience.edition)
    people, opted_out = messaging.resolve(db, body.audience)
    reach, missing, dupes = messaging.recipients(people, body.channel)
    by_kind: dict[str, int] = {}
    for p, _a in reach:
        by_kind[p.kind] = by_kind.get(p.kind, 0) + 1
    return {
        "people": len(people), "recipients": len(reach), "no_address": missing, "duplicates": dupes, "opted_out": opted_out,
        "by_kind": by_kind, "label": messaging.label(db, body.audience),
        "sample": [{"kind": p.kind, "name": p.name or "Unnamed"} for p, _a in reach[:8]],
        "too_many": len(reach) > messaging.MAX_RECIPIENTS,
    }


@router.post("/test")
def send_test(body: Content, db: Session = Depends(get_db), actor: models.Staff = Depends(oauth2.require(Permission.NOTIFICATIONS_SEND))):
    """Send the message to yourself first, exactly as others will get it."""
    _ready(body.channel)
    send_limiter.check(f"msg:{actor.id}")
    me = messaging.Person("staff", actor.id, actor.name, actor.email, actor.phone_number)
    to = messaging.address(me, body.channel)
    if not to:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Your account has no phone number to send a test to. Add one on your profile." if body.channel == "sms" else "Your account's email can't be used.")
    message_id, error = messaging.send_one(body.channel, me, to, body.subject, body.heading, body.message)
    if not message_id:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"Termii didn't accept it: {error}")
    return {"status": "sent", "to": to if body.channel == "email" else f"…{to[-4:]}"}


@router.post("", status_code=status.HTTP_202_ACCEPTED)
def send(body: SendIn, background: BackgroundTasks, db: Session = Depends(get_db), actor: models.Staff = Depends(oauth2.require(Permission.NOTIFICATIONS_SEND))):
    """Send to everyone the audience covers. Returns at once; sending carries on in the background."""
    _ready(body.channel)
    send_limiter.check(f"msg:{actor.id}")
    body.audience.edition = _edition(db, body.audience.edition)
    people, _opted = messaging.resolve(db, body.audience)
    reach, _missing, _dupes = messaging.recipients(people, body.channel)
    if not reach:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Nobody in that selection has {'a phone number' if body.channel == 'sms' else 'an email address'}.")
    if len(reach) > messaging.MAX_RECIPIENTS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"That's {len(reach)} people; send to at most {messaging.MAX_RECIPIENTS} at a time.")
    batch = models.MessageBatch(
        edition=body.audience.edition, channel=body.channel,
        subject=(body.subject or "").strip() or None if body.channel == "email" else None,
        heading=(body.heading or "").strip() or None if body.channel == "email" else None,
        body=body.message, audience=body.audience.model_dump(), audience_label=messaging.label(db, body.audience),
        status="sending", total=len(reach), created_by=actor.id, created_by_name=actor.name,
    )
    batch.recipients = [models.MessageRecipient(kind=p.kind, person_id=p.id, name=p.name, address=a) for p, a in reach]
    db.add(batch)
    n = len(reach)
    log_activity(db, actor, "notify", f"sent {'an SMS' if body.channel == 'sms' else 'an email'} to", f"{n} {'person' if n == 1 else 'people'} ({batch.audience_label})", batch.edition)
    db.commit()
    background.add_task(messaging.deliver, batch.id)
    return _batch_out(batch)


@router.get("")
def history(edition: Optional[int] = Query(None), db: Session = Depends(get_db), _: models.Staff = Depends(oauth2.require(Permission.NOTIFICATIONS_HISTORY))):
    year = _edition(db, edition)
    B = models.MessageBatch
    return [_batch_out(b) for b in db.scalars(select(B).where(B.edition == year).order_by(B.created_at.desc()).limit(200))]


@router.get("/{batch_id}")
def batch_detail(batch_id: int, db: Session = Depends(get_db), _: models.Staff = Depends(oauth2.require(Permission.NOTIFICATIONS_HISTORY))):
    b = db.get(models.MessageBatch, batch_id)
    if b is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Message not found")
    R = models.MessageRecipient
    rows = db.scalars(select(R).where(R.batch_id == b.id).order_by(R.status != "failed", R.id))
    return {**_batch_out(b), "recipients": [{"id": r.id, "kind": r.kind, "person_id": r.person_id, "name": r.name, "address": r.address, "status": r.status, "error": r.error, "sent_at": r.sent_at} for r in rows]}


@router.post("/{batch_id}/retry", status_code=status.HTTP_202_ACCEPTED)
def retry(batch_id: int, background: BackgroundTasks, db: Session = Depends(get_db), actor: models.Staff = Depends(oauth2.require(Permission.NOTIFICATIONS_SEND))):
    """Try again for everyone it didn't reach (failed, or interrupted before sending)."""
    b = db.get(models.MessageBatch, batch_id)
    if b is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Message not found")
    _ready(b.channel)
    R = models.MessageRecipient
    again = list(db.scalars(select(R).where(R.batch_id == b.id, R.status.in_(("failed", "pending")))))
    if not again:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Everyone already got this message.")
    for r in again:
        r.status, r.error = "pending", None
    b.status, b.finished_at = "sending", None
    log_activity(db, actor, "notify", "re-sent a message to", f"{len(again)} people it hadn't reached", b.edition)
    db.commit()
    background.add_task(messaging.deliver, b.id)
    return _batch_out(b)
