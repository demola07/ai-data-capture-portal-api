"""Helpers shared by the record routes: references, timeline and the activity log."""
import secrets
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models

_THEME_TAG = {2024: "FG", 2025: "NA", 2026: "CT"}
_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"  # no 0/O or 1/I, easy to read out on a call


def new_reference(db: Session, edition: int) -> str:
    """e.g. 26CT-7K2P. Short enough to read over the phone; retried on the rare clash."""
    prefix = f"{str(edition)[2:]}{_THEME_TAG.get(edition, 'YM')}-"
    for _ in range(10):
        ref = prefix + "".join(secrets.choice(_ALPHABET) for _ in range(4))
        if not db.scalar(select(models.Counsellee.id).where(models.Counsellee.reference == ref)):
            return ref
    return prefix + "".join(secrets.choice(_ALPHABET) for _ in range(6))


def note(staff: Optional[models.Staff], type_: str, text: str, author: Optional[str] = None) -> models.TimelineEntry:
    return models.TimelineEntry(staff_id=staff.id if staff else None, author=author or (staff.name if staff else "System"), type=type_, text=text)


def log_activity(db: Session, actor: Optional[models.Staff], kind: str, action: str, target: str, edition: Optional[int] = None, actor_name: Optional[str] = None) -> None:
    db.add(
        models.ActivityLog(
            staff_id=actor.id if actor else None,
            actor=actor_name or (actor.name if actor else "Website"),
            kind=kind,
            action=action,
            target=target[:200],
            edition=edition,
        )
    )
