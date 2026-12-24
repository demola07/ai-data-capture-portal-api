"""Messages from the portal: work out who gets one, personalise it, and send it through Termii.

An audience is a list of groups (converts, counsellees, the team), each narrowed by filters, plus
people picked by name, plus phone numbers and emails typed in that needn't be in the portal at all. Within a filter the values are alternatives (Lagos OR Ogun); separate
filters must all match (in Lagos AND not yet contacted). Converts who said they don't want to be
followed up are always left out. Anyone who appears twice gets the message once.
"""
from __future__ import annotations

import logging
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field
from sqlalchemy import false, func, or_, select
from sqlalchemy.orm import Session

from .. import models
from ..config import settings
from . import termii

logger = logging.getLogger("ymr.messaging")

Kind = Literal["converts", "counsellees", "team"]
Channel = Literal["sms", "email"]

GROUP_LABEL = {"converts": "Converts", "counsellees": "Counsellees", "team": "Team"}
PERSON_KIND = {"converts": "convert", "counsellees": "counsellee", "team": "staff"}
MAX_RECIPIENTS = 5000
SMS_MAX = 918  # six SMS pages
EMAIL_MAX = 6000

REASON = {
    "convert": "You're getting this because you filled in a new-believer card or form at YMR.",
    "counsellee": "You're getting this because you asked to talk to a counsellor at YMR.",
    "staff": "You're getting this because you serve on the YMR Counselling & Follow-up team.",
    "other": "You're getting this from the YMR Counselling & Follow-up team.",
}
MAX_TYPED = 2000

# Labels for stored values, matching the portal
VALUE_LABELS: dict[str, dict[Any, str]] = {
    "follow_up_status": {"new": "Not yet contacted", "contacted": "Contacted", "connected": "Connected to church", "discipled": "Discipled", "unreachable": "Unreachable"},
    "status": {"pending": "Pending", "assigned": "Assigned", "in-session": "In session", "follow-up": "Follow-up", "resolved": "Resolved"},
    "urgency": {"high": "High", "medium": "Medium", "low": "Low"},
    "role": {"user": "Counsellor", "admin": "Admin", "super-admin": "Super admin"},
    "is_student": {True: "Students", False: "Not students"},
    "online": {True: "Decided online", False: "Decided onsite"},
    "source": {"form-upload": "Paper card (AI)", "web-form": "Website form", "manual": "Typed in", "import": "Imported"},
}
NOT_GIVEN = "Not given"


@dataclass(frozen=True)
class Field_:
    key: str
    label: str
    column: Any
    kind: str = "value"  # value | bool | array | staff


def _fields() -> dict[str, list[Field_]]:
    C, K, S = models.Convert, models.Counsellee, models.Staff
    return {
        "converts": [
            Field_("follow_up_status", "Follow-up stage", C.follow_up_status),
            Field_("assigned", "Counsellor", C.assigned_to, "staff"),
            Field_("state", "State", C.state),
            Field_("gender", "Gender", C.gender),
            Field_("age_group", "Age group", C.age_group),
            Field_("is_student", "Student", C.is_student, "bool"),
            Field_("online", "Where they decided", C.online, "bool"),
            Field_("denomination", "Church background", C.denomination),
            Field_("source", "How they came in", C.source),
        ],
        "counsellees": [
            Field_("status", "Case status", K.status),
            Field_("urgency", "Urgency", K.urgency),
            Field_("topics", "Topic", K.topics, "array"),
            Field_("assigned", "Counsellor", K.assigned_to, "staff"),
            Field_("state", "State", K.state),
            Field_("gender", "Gender", K.gender),
            Field_("age_group", "Age group", K.age_group),
            Field_("is_student", "Student", K.is_student, "bool"),
            Field_("preferred_mode", "Preferred contact", K.preferred_mode),
        ],
        "team": [
            Field_("role", "Role", S.role),
            Field_("state", "State", S.state),
            Field_("gender", "Gender", S.gender),
        ],
    }


FIELDS = _fields()
MODEL = {"converts": models.Convert, "counsellees": models.Counsellee, "team": models.Staff}


class Group(BaseModel):
    kind: Kind
    filters: dict[str, list[Any]] = {}


class Picked(BaseModel):
    kind: Literal["convert", "counsellee", "staff"]
    id: int


class Audience(BaseModel):
    edition: Optional[int] = None
    groups: list[Group] = []
    people: list[Picked] = Field(default=[], max_length=MAX_RECIPIENTS)
    # Phone numbers or emails typed in, one per entry, optionally with a name: "Ada Obi 0803 111 1111"
    typed: list[str] = Field(default=[], max_length=MAX_TYPED)


@dataclass
class Person:
    kind: str  # convert | counsellee | staff | other (typed in)
    id: Optional[int]
    name: Optional[str]
    email: Optional[str]
    phone: Optional[str]


# ----------------------------------------------------------------- audience


def _base(kind: str, edition: int, opted_out: bool = False):
    """Everyone in a group this edition. For converts, opted_out=True gives instead those who said no to follow-up."""
    M = MODEL[kind]
    if kind == "team":
        return select(M).where(M.status == "active", M.editions.any(models.StaffEdition.edition == edition))
    q = select(M).where(M.edition == edition)
    if kind == "converts":
        q = q.where(M.availability_for_follow_up.is_(False) if opted_out else M.availability_for_follow_up.is_not(False))
    return q


def _where(f: Field_, values: list[Any]):
    real = [v for v in values if v is not None and v != "__none__"]
    none = len(real) < len(values)
    if f.kind == "array":
        cond = f.column.overlap(real) if real else false()
        return or_(cond, func.cardinality(f.column) == 0) if none else cond
    if f.kind == "bool":
        real = [v in (True, "true", "1", 1) for v in real]
    if f.kind == "staff":
        real = [int(v) for v in real]
    if f.key == "role":
        from ..utils import Role
        real = [Role(v) for v in real if v in {r.value for r in Role}]
    cond = f.column.in_(real) if real else false()
    return or_(cond, f.column.is_(None)) if none else cond


def _group_query(g: Group, edition: int, opted_out: bool = False):
    q = _base(g.kind, edition, opted_out)
    fields = {f.key: f for f in FIELDS[g.kind]}
    for key, values in g.filters.items():
        if key in fields and values:
            q = q.where(_where(fields[key], values))
    return q


def _person(kind: str, row) -> Person:
    return Person(PERSON_KIND[kind], row.id, row.name, row.email, row.phone_number)


_EMAIL_IN = re.compile(r"[^@\s<>\"',;()]+@[^@\s<>\"',;()]+\.[A-Za-z]{2,}")
_PHONE_IN = re.compile(r"(?:\+|00)?\d[\d\s().-]{6,}\d")


def parse_typed(entries: list[str]) -> tuple[list[Person], list[str]]:
    """Turn typed entries into people with an email or a phone (and a name if one was written
    alongside), plus the entries that hold neither. An entry may itself hold several lines."""
    chunks = [c.strip() for e in entries for c in re.split(r"[\n,;]+", e or "") if c.strip()]
    people, bad = [], []
    for c in chunks[:MAX_TYPED]:
        email = phone = None
        m = _EMAIL_IN.search(c)
        if m:
            email = m.group(0).lower()
        else:
            m = _PHONE_IN.search(c)
            if m and termii.normalize_phone(m.group(0)):
                phone = m.group(0)
        if not m or not (email or phone):
            bad.append(c[:80])
            continue
        name = re.sub(r"[<>\"'():|-]+", " ", c[: m.start()] + " " + c[m.end():])
        name = " ".join(name.split())[:120] or None
        people.append(Person("other", None, name, email, phone))
    return people, bad


def resolve(db: Session, audience: Audience) -> tuple[list[Person], int]:
    """Everyone the audience covers, in a stable order, and how many converts were left out because they opted out."""
    edition = audience.edition or settings.CURRENT_EDITION
    out: dict[tuple[str, int], Person] = {}
    for g in audience.groups:
        for row in db.scalars(_group_query(g, edition).order_by(MODEL[g.kind].id)):
            out.setdefault((PERSON_KIND[g.kind], row.id), _person(g.kind, row))
    by_kind: dict[str, list[int]] = {}
    for p in audience.people:
        by_kind.setdefault(p.kind, []).append(p.id)
    back = {v: k for k, v in PERSON_KIND.items()}
    opted_out = 0
    for kind, ids in by_kind.items():
        group = back[kind]
        M = MODEL[group]
        for row in db.scalars(select(M).where(M.id.in_(ids)).order_by(M.id)):
            if group == "converts" and row.availability_for_follow_up is False:
                opted_out += 1
                continue
            if group == "team" and row.status != "active":
                continue
            out.setdefault((kind, row.id), _person(group, row))
    typed, _bad = parse_typed(audience.typed)
    for i, p in enumerate(typed):
        out.setdefault(("other", -i - 1), p)
    skipped: set[int] = set()
    for g in audience.groups:
        if g.kind == "converts":
            skipped.update(db.scalars(_group_query(g, edition, opted_out=True).with_only_columns(models.Convert.id)))
    return list(out.values()), opted_out + len(skipped)


def address(p: Person, channel: Channel) -> Optional[str]:
    if channel == "sms":
        return termii.normalize_phone(p.phone)
    e = (p.email or "").strip().lower()
    return e if re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", e) else None


def recipients(people: list[Person], channel: Channel) -> tuple[list[tuple[Person, str]], int, int]:
    """(person, address) for each unique address; plus how many had no usable address, and how many were duplicates."""
    seen: set[str] = set()
    out, missing, dupes = [], 0, 0
    for p in people:
        a = address(p, channel)
        if not a:
            missing += 1
        elif a in seen:
            dupes += 1
        else:
            seen.add(a)
            out.append((p, a))
    return out, missing, dupes


def _value_label(key: str, value: Any, staff_names: dict[int, str]) -> str:
    if value is None or value == "__none__":
        return "Not assigned" if key == "assigned" else NOT_GIVEN
    if key == "assigned":
        return staff_names.get(int(value), "Someone")
    if key in ("is_student", "online"):
        value = value in (True, "true", "1", 1)
    return VALUE_LABELS.get(key, {}).get(value, str(value))


def label(db: Session, audience: Audience) -> str:
    """A short description of the audience, e.g. "Converts · Lagos, Ogun · Not yet contacted + 2 people"."""
    staff_ids = {int(v) for g in audience.groups for v in g.filters.get("assigned", []) if v not in (None, "__none__")}
    names = dict(db.execute(select(models.Staff.id, models.Staff.name).where(models.Staff.id.in_(staff_ids))).all()) if staff_ids else {}
    parts = []
    for g in audience.groups:
        bits = [GROUP_LABEL[g.kind] if g.kind != "team" else "The team"]
        for f in FIELDS[g.kind]:
            vals = g.filters.get(f.key) or []
            if vals:
                bits.append(", ".join(_value_label(f.key, v, names) for v in vals))
        parts.append(" · ".join(bits))
    text = " and ".join(parts)
    extra = []
    if audience.people:
        n = len(audience.people)
        extra.append(f"{n} {'person' if n == 1 else 'people'} picked")
    typed, _bad = parse_typed(audience.typed)
    if typed:
        extra.append(f"{len(typed)} typed in")
    if extra:
        text = " + ".join([text, *extra]) if text else " + ".join(extra)
    return text[:300] or "Nobody"


def options(db: Session, edition: int) -> dict:
    """Each group's filters with the values that exist this edition and how many people have each."""
    staff_names = dict(db.execute(select(models.Staff.id, models.Staff.name)).all())
    out = {}
    for kind, fields in FIELDS.items():
        base = _base(kind, edition).subquery()
        total = db.scalar(select(func.count()).select_from(base)) or 0
        fs = []
        for f in fields:
            col = base.c[f.column.key]
            if f.kind == "array":
                v = func.unnest(col).label("v")
                rows = db.execute(select(v, func.count()).select_from(base).group_by(v)).all()
                empty = db.scalar(select(func.count()).select_from(base).where(func.cardinality(col) == 0)) or 0
                if empty:
                    rows = [*rows, (None, empty)]
            else:
                rows = db.execute(select(col, func.count()).group_by(col)).all()
            values = []
            for value, count in rows:
                if f.key == "role" and value is not None:
                    value = getattr(value, "value", value)
                values.append({"value": "__none__" if value is None else value, "label": _value_label(f.key, value, staff_names), "count": count})
            values.sort(key=lambda x: (x["value"] == "__none__", -x["count"], x["label"]))
            fs.append({"key": f.key, "label": f.label, "values": values})
        out[kind] = {"label": GROUP_LABEL[kind], "count": total, "fields": fs}
    return out


# ----------------------------------------------------------------- the message


def first_name(name: Optional[str]) -> str:
    word = (name or "").strip().split()
    if not word:
        return "there"
    w = word[0]
    return w.capitalize() if w.isupper() or w.islower() else w


_NAME = re.compile(r"\{\s*(first_?name|name)\s*\}", re.I)


def personalise(text: str, p: Person) -> str:
    return _NAME.sub(first_name(p.name), text)


def tidy(text: str) -> str:
    text = text.replace("\r\n", "\n").strip()
    return re.sub(r"\n{3,}", "\n\n", text)


def channel_ready(channel: Channel) -> bool:
    return termii.sms_configured() if channel == "sms" else termii.email_configured(settings.TERMII_TEMPLATE_MESSAGE)


def send_one(channel: Channel, p: Person, to: str, subject: Optional[str], heading: Optional[str], body: str) -> tuple[Optional[str], Optional[str]]:
    text = personalise(body, p)
    if channel == "sms":
        return termii.sms(to, text, "message SMS")
    variables = {
        "first_name": first_name(p.name),
        "heading": personalise(heading or subject or "A message from YMR Counselling", p),
        "message": text,
        "reason": REASON.get(p.kind, REASON["convert"]),
        "contact_phones": settings.MESSAGE_CONTACT_PHONES,
        "contact_email": settings.MESSAGE_CONTACT_EMAIL,
    }
    return termii.template_email(to, personalise(subject or "A message from YMR Counselling", p), settings.TERMII_TEMPLATE_MESSAGE, variables, "message email")


def deliver(batch_id: int) -> None:
    """Send every pending recipient of a batch (runs after the request has returned)."""
    from ..database import SessionLocal

    db = SessionLocal()
    try:
        batch = db.get(models.MessageBatch, batch_id)
        if batch is None:
            return
        pending = list(db.scalars(select(models.MessageRecipient).where(models.MessageRecipient.batch_id == batch_id, models.MessageRecipient.status == "pending").order_by(models.MessageRecipient.id)))

        def work(r: models.MessageRecipient):
            p = Person(r.kind, r.person_id, r.name, r.address if batch.channel == "email" else None, r.address if batch.channel == "sms" else None)
            try:
                return r, send_one(batch.channel, p, r.address, batch.subject, batch.heading, batch.body)
            except Exception as e:  # noqa: BLE001 — one bad send mustn't stop the rest
                logger.exception("message %s: send failed", batch_id)
                return r, (None, f"Couldn't send ({type(e).__name__})")

        with ThreadPoolExecutor(max_workers=4) as pool:
            for i, (r, (message_id, error)) in enumerate(pool.map(work, pending), start=1):
                r.status, r.message_id, r.error = ("sent", message_id, None) if message_id else ("failed", None, error)
                r.sent_at = datetime.now(timezone.utc)
                if i % 25 == 0:
                    _tally(db, batch)
                    db.commit()
        _tally(db, batch, finished=True)
        db.commit()
    except Exception:  # noqa: BLE001
        logger.exception("message %s: delivery stopped", batch_id)
        db.rollback()
    finally:
        db.close()


def _tally(db: Session, batch: models.MessageBatch, finished: bool = False) -> None:
    db.flush()
    R = models.MessageRecipient
    counts = dict(db.execute(select(R.status, func.count()).where(R.batch_id == batch.id).group_by(R.status)).all())
    batch.sent, batch.failed = counts.get("sent", 0), counts.get("failed", 0)
    batch.total = sum(counts.values())
    if finished:
        batch.status = "sent" if not batch.failed else "failed" if not batch.sent else "partial"
        batch.finished_at = datetime.now(timezone.utc)
