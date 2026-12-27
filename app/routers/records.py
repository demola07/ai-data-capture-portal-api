"""
Converts and counsellees for the staff portal.

Lists return a whole edition at once (a few thousand rows at most), which the
portal filters, sorts and charts in the browser. Every status or assignment
change writes an entry to the person's timeline and to the activity log.
"""
from datetime import datetime, timezone
from typing import Optional, Union

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .. import models, oauth2
from ..config import settings
from ..database import get_db
from ..permissions import Permission, has_permission
from ..records_schemas import (
    BulkConvertPatch,
    BulkCounselleePatch,
    ConvertIn,
    ConvertOut,
    CounselleeIn,
    CounselleeOut,
    IdsIn,
    NoteIn,
    StaffDirectoryEntry,
)
from ..services.records import log_activity, new_reference, note
from ..services.triage import triage
from .app_settings import capture_must_be_on  # the capture page saves through these routes

router = APIRouter(tags=["Records"])

Person = Union[models.Convert, models.Counsellee]


def _edition(db: Session, year: Optional[int]) -> int:
    year = year or settings.CURRENT_EDITION
    if not db.get(models.Edition, year):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"Unknown edition {year}")
    return year


def _staff_name(db: Session, staff_id: Optional[int]) -> str:
    if staff_id is None:
        return "nobody"
    s = db.get(models.Staff, staff_id)
    if s is None or s.status != "active":
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="That counsellor isn't an active team member")
    return s.name


def _label(rows: list[Person], noun: str) -> str:
    if len(rows) == 1:
        return rows[0].name or f"a {noun}"
    return f"{len(rows)} {noun}s"


def _apply(db: Session, row: Person, changes: dict, actor: models.Staff, status_field: str) -> None:
    """Apply a patch to one record and write what changed to its timeline."""
    if status_field in changes and changes[status_field] != getattr(row, status_field):
        row.notes.append(note(actor, "status", f"Status changed to {changes[status_field]}"))
        if isinstance(row, models.Convert) and changes[status_field] != "new":
            row.last_contacted_at = datetime.now(timezone.utc)
    if "assigned_to" in changes and changes["assigned_to"] != row.assigned_to:
        row.notes.append(note(actor, "assignment", f"Assigned to {_staff_name(db, changes['assigned_to'])}"))
        # Assigning a waiting counsellee moves it along
        if isinstance(row, models.Counsellee) and row.status == "pending" and changes["assigned_to"] and status_field not in changes:
            row.status = "assigned"
    for key, value in changes.items():
        setattr(row, key, value)


def _load(db: Session, model, ids: list[int]) -> list:
    rows = list(db.scalars(select(model).where(model.id.in_(ids))))
    if len(rows) != len(set(ids)):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Some records were not found")
    return rows


# ---- directory (for showing who's assigned) ---------------------------------------


@router.get("/staff-directory", response_model=list[StaffDirectoryEntry])
def staff_directory(db: Session = Depends(get_db), _: models.Staff = Depends(oauth2.require(Permission.CONVERTS_READ))):
    return list(db.scalars(select(models.Staff).where(models.Staff.status == "active").order_by(models.Staff.name)))


# ---- converts ---------------------------------------------------------------------


@router.get("/converts", response_model=list[ConvertOut])
def list_converts(edition: Optional[int] = Query(None), db: Session = Depends(get_db), _: models.Staff = Depends(oauth2.require(Permission.CONVERTS_READ))):
    year = _edition(db, edition)
    return list(db.scalars(select(models.Convert).where(models.Convert.edition == year).order_by(models.Convert.created_at.desc())))


@router.get("/converts/{convert_id}", response_model=ConvertOut)
def get_convert(convert_id: int, db: Session = Depends(get_db), _: models.Staff = Depends(oauth2.require(Permission.CONVERTS_READ))):
    row = db.get(models.Convert, convert_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Convert not found")
    return row


def _new_convert(db: Session, body: ConvertIn, actor: models.Staff) -> models.Convert:
    data = body.model_dump(exclude={"edition"})
    row = models.Convert(**data, edition=_edition(db, body.edition), follow_up_status="new")
    how = {"form-upload": "Captured from altar-call form (AI)", "web-form": "Submitted via the website", "manual": "Added manually", "import": "Imported"}[body.source]
    row.notes.append(note(actor, "created", how))
    if body.unusable_email:
        row.notes.append(note(actor, "note", f'Email to check: "{body.unusable_email}" isn\'t a complete address, so the email was left blank.'))
    db.add(row)
    return row


@router.post("/converts", status_code=status.HTTP_201_CREATED, response_model=ConvertOut, dependencies=[Depends(capture_must_be_on)])
def create_convert(body: ConvertIn, db: Session = Depends(get_db), actor: models.Staff = Depends(oauth2.require(Permission.CAPTURE_USE))):
    row = _new_convert(db, body, actor)
    log_activity(db, actor, "create", "added convert", row.name or "unnamed", row.edition)
    db.commit()
    db.refresh(row)
    return row


@router.post("/converts/batch", status_code=status.HTTP_201_CREATED, response_model=list[ConvertOut], dependencies=[Depends(capture_must_be_on)])
def create_converts(body: list[ConvertIn], db: Session = Depends(get_db), actor: models.Staff = Depends(oauth2.require(Permission.CAPTURE_USE))):
    """Save a batch of reviewed forms from AI capture in one go."""
    if not 1 <= len(body) <= 200:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Send between 1 and 200 records")
    rows = [_new_convert(db, item, actor) for item in body]
    log_activity(db, actor, "capture", "saved", f"{len(rows)} convert forms", rows[0].edition)
    db.commit()
    for r in rows:
        db.refresh(r)
    return rows


@router.patch("/converts", response_model=list[ConvertOut])
def update_converts(body: BulkConvertPatch, db: Session = Depends(get_db), actor: models.Staff = Depends(oauth2.require(Permission.CONVERTS_WRITE))):
    rows = _load(db, models.Convert, body.ids)
    changes = body.patch.model_dump(exclude_unset=True)
    for row in rows:
        _apply(db, row, changes, actor, "follow_up_status")
        if body.note:
            row.notes.append(note(actor, "note", body.note))
    log_activity(db, actor, "edit", "updated", _label(rows, "convert"), rows[0].edition)
    db.commit()
    return [db.get(models.Convert, r.id) for r in rows]


@router.post("/converts/delete", status_code=status.HTTP_204_NO_CONTENT)
def delete_converts(body: IdsIn, db: Session = Depends(get_db), actor: models.Staff = Depends(oauth2.require(Permission.RECORDS_DELETE))):
    rows = _load(db, models.Convert, body.ids)
    label, edition = _label(rows, "convert"), rows[0].edition
    db.execute(delete(models.Convert).where(models.Convert.id.in_(body.ids)))
    log_activity(db, actor, "delete", "deleted", label, edition)
    db.commit()


# ---- counsellees ----------------------------------------------------------------


def _only_own(actor: models.Staff) -> Optional[int]:
    """None if the actor sees every counsellee; their staff id if only those assigned to them."""
    if has_permission(actor.role, Permission.COUNSELLEES_READ):
        return None
    if has_permission(actor.role, Permission.COUNSELLEES_OWN):
        return actor.id
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Your role doesn't allow this action")


@router.get("/counsellees", response_model=list[CounselleeOut])
def list_counsellees(edition: Optional[int] = Query(None), db: Session = Depends(get_db), actor: models.Staff = Depends(oauth2.get_current_user)):
    own = _only_own(actor)
    year = _edition(db, edition)
    q = select(models.Counsellee).where(models.Counsellee.edition == year)
    if own is not None:
        q = q.where(models.Counsellee.assigned_to == own)
    return list(db.scalars(q.order_by(models.Counsellee.created_at.desc())))


@router.get("/counsellees/{counsellee_id}", response_model=CounselleeOut)
def get_counsellee(counsellee_id: int, db: Session = Depends(get_db), actor: models.Staff = Depends(oauth2.get_current_user)):
    own = _only_own(actor)
    row = db.get(models.Counsellee, counsellee_id)
    if row is None or (own is not None and row.assigned_to != own):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Counsellee not found")
    return row


def new_counsellee(db: Session, body: CounselleeIn, actor: Optional[models.Staff], author: Optional[str] = None) -> models.Counsellee:
    edition = _edition(db, body.edition)
    topics, urgency = triage(body.counselling_reason, body.topics, body.topic_other)
    row = models.Counsellee(
        **body.model_dump(exclude={"edition", "topics"}),
        edition=edition,
        topics=topics,
        urgency=urgency,
        status="pending",
        reference=new_reference(db, edition),
    )
    row.notes.append(note(actor, "created", "Counselling request received", author=author))
    db.add(row)
    return row


@router.post("/counsellees", status_code=status.HTTP_201_CREATED, response_model=CounselleeOut, dependencies=[Depends(capture_must_be_on)])
def create_counsellee(body: CounselleeIn, db: Session = Depends(get_db), actor: models.Staff = Depends(oauth2.require(Permission.COUNSELLEES_WRITE))):
    row = new_counsellee(db, body, actor)
    log_activity(db, actor, "create", "registered counsellee", row.name or row.reference, row.edition)
    db.commit()
    db.refresh(row)
    return row


@router.patch("/counsellees", response_model=list[CounselleeOut])
def update_counsellees(body: BulkCounselleePatch, db: Session = Depends(get_db), actor: models.Staff = Depends(oauth2.get_current_user)):
    own = None if has_permission(actor.role, Permission.COUNSELLEES_WRITE) else _only_own(actor)
    rows = _load(db, models.Counsellee, body.ids)
    changes = body.patch.model_dump(exclude_unset=True)
    if own is not None:
        # A counsellor updates only the people assigned to them, and can't hand them on
        if any(r.assigned_to != own for r in rows):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Some records were not found")
        if "assigned_to" in changes:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only an admin can reassign a counsellee")
    report_sent = "session_report" in changes
    report = ((changes.pop("session_report", None) or "").strip() or None) if report_sent else None
    for row in rows:
        _apply(db, row, changes, actor, "status")
        if report_sent and report != row.session_report:
            row.notes.append(note(actor, "note", "Session report updated" if row.session_report else "Session report written"))
            row.session_report = report
            row.report_updated_at = datetime.now(timezone.utc)
            row.report_by = actor.name
        if body.note:
            row.notes.append(note(actor, "note", body.note))
    log_activity(db, actor, "edit", "updated", _label(rows, "counsellee"), rows[0].edition)
    db.commit()
    return [db.get(models.Counsellee, r.id) for r in rows]


@router.post("/counsellees/delete", status_code=status.HTTP_204_NO_CONTENT)
def delete_counsellees(body: IdsIn, db: Session = Depends(get_db), actor: models.Staff = Depends(oauth2.require(Permission.RECORDS_DELETE))):
    rows = _load(db, models.Counsellee, body.ids)
    label, edition = _label(rows, "counsellee"), rows[0].edition
    db.execute(delete(models.Counsellee).where(models.Counsellee.id.in_(body.ids)))
    log_activity(db, actor, "delete", "deleted", label, edition)
    db.commit()


# ---- timeline notes ------------------------------------------------------------


@router.post("/{kind}/{record_id}/notes", status_code=status.HTTP_201_CREATED)
def add_note(kind: str, record_id: int, body: NoteIn, db: Session = Depends(get_db), actor: models.Staff = Depends(oauth2.get_current_user)):
    model, perm = {"converts": (models.Convert, Permission.CONVERTS_WRITE), "counsellees": (models.Counsellee, Permission.COUNSELLEES_WRITE)}.get(kind, (None, None))
    if model is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")
    # A counsellor may log calls and notes on the counsellees assigned to them
    own = None
    if not has_permission(actor.role, perm):
        if model is not models.Counsellee or not has_permission(actor.role, Permission.COUNSELLEES_OWN):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Your role doesn't allow this action")
        own = actor.id
    row = db.get(model, record_id)
    if row is None or (own is not None and row.assigned_to != own):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Record not found")
    entry = note(actor, body.type, body.text)
    row.notes.append(entry)
    if isinstance(row, models.Convert) and body.type in ("call", "sms", "whatsapp", "email"):
        row.last_contacted_at = datetime.now(timezone.utc)
    db.commit()
    return {"id": entry.id, "at": entry.created_at, "by": entry.author, "type": entry.type, "text": entry.text}
