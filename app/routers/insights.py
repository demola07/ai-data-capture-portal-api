"""
Analytics, the activity log and the export log.

The summary mirrors summarise() in the portal (src/data/analytics.ts) field for
field, so mock and live numbers mean the same thing. An edition holds a few
thousand rows at most, so it is computed in Python over one query per table.
"""
from collections import Counter
from typing import Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, noload

from .. import models, oauth2
from ..database import get_db
from ..permissions import Permission, has_permission
from .records import _edition

router = APIRouter(tags=["Insights"])

FOLLOW_UP_ORDER = ["new", "contacted", "connected", "discipled"]
FUNNEL_LABEL = {"new": "Captured", "contacted": "Contacted", "connected": "Connected to church", "discipled": "Discipled"}
AGE_GROUPS = ["Under 18", "18-24", "25-30", "31-35", "36-45", "46+"]
SOURCE_LABEL = {"form-upload": "AI form capture", "web-form": "Web form", "manual": "Manual entry", "import": "Import"}


def _tally(values, top: Optional[int] = None) -> list[dict]:
    counts = Counter(v for v in values if v)
    out = [{"label": k, "value": n} for k, n in counts.most_common()]
    if not top or len(out) <= top:
        return out
    head = [c for c in out if c["label"] != "Other"][:top]
    rest = sum(c["value"] for c in out if c not in head)
    return head + ([{"label": "Other", "value": rest}] if rest else [])


def summarise(db: Session, edition: int, include_counsellees: bool) -> dict:
    cv = list(db.scalars(select(models.Convert).options(noload(models.Convert.notes)).where(models.Convert.edition == edition)))
    cs = list(db.scalars(select(models.Counsellee).options(noload(models.Counsellee.notes)).where(models.Counsellee.edition == edition))) if include_counsellees else []
    team = list(db.scalars(select(models.Staff).where(models.Staff.status != "pending", models.Staff.editions.any(models.StaffEdition.edition == edition))))
    people = [*cv, *cs]

    daily: dict[str, dict] = {}
    for kind, rows in (("converts", cv), ("counsellees", cs)):
        for r in rows:
            d = daily.setdefault(r.created_at.date().isoformat(), {"converts": 0, "counsellees": 0})
            d[kind] += 1

    hours = sorted((r.last_contacted_at - r.created_at).total_seconds() / 3600 for r in cv if r.last_contacted_at)

    def rank(s: str) -> int:
        return 1 if s == "unreachable" else FOLLOW_UP_ORDER.index(s) if s in FOLLOW_UP_ORDER else 0

    funnel = [
        {"label": FUNNEL_LABEL[s], "value": sum(1 for c in cv if rank(c.follow_up_status) >= i and not (c.follow_up_status == "unreachable" and i > 0))}
        for i, s in enumerate(FOLLOW_UP_ORDER)
    ]

    load: dict[int, dict] = {}
    for c in cs:
        if c.assigned_to:
            item = load.setdefault(c.assigned_to, {"open": 0, "total": 0})
            item["total"] += 1
            item["open"] += c.status != "resolved"
    for c in cv:
        if c.assigned_to:
            item = load.setdefault(c.assigned_to, {"open": 0, "total": 0})
            item["total"] += 1
            item["open"] += c.follow_up_status in ("new", "contacted")
    names = {s.id: s.name for s in db.scalars(select(models.Staff).where(models.Staff.id.in_(load.keys())))} if load else {}

    n_cv, n_people = len(cv), len(people)
    return {
        "edition": edition,
        "converts": n_cv,
        "counsellees": len(cs),
        "counsellors": len(team),
        "followUpRate": sum(c.follow_up_status != "new" for c in cv) / n_cv if n_cv else 0,
        "connectedRate": sum(c.follow_up_status in ("connected", "discipled") for c in cv) / n_cv if n_cv else 0,
        "unreachable": sum(c.follow_up_status == "unreachable" for c in cv),
        "counselleesResolved": sum(c.status == "resolved" for c in cs),
        "highUrgencyOpen": sum(c.urgency == "high" and c.status != "resolved" for c in cs),
        "unassignedCounsellees": sum(not c.assigned_to for c in cs),
        "medianHoursToFirstContact": hours[len(hours) // 2] if hours else None,
        "daily": [{"date": k, **v} for k, v in sorted(daily.items())],
        "funnel": funnel,
        "topics": _tally(t for c in cs for t in (c.topics or [])),
        "urgency": [{"label": u, "value": sum(c.urgency == u for c in cs)} for u in ("high", "medium", "low")],
        "gender": _tally(p.gender for p in people),
        "ageGroups": [{"label": a, "value": sum(p.age_group == a for p in people)} for a in AGE_GROUPS],
        "states": _tally((p.state for p in people), top=10),
        "denominations": _tally((p.denomination for p in people), top=8),
        "onlineShare": sum(bool(c.online) for c in cv) / n_cv if n_cv else 0,
        "studentShare": sum(bool(p.is_student) for p in people) / n_people if n_people else 0,
        "sources": _tally(SOURCE_LABEL.get(p.source, p.source) for p in people),
        "counsellorLoad": sorted(
            ({"id": sid, "name": names.get(sid, str(sid)), **v} for sid, v in load.items()), key=lambda x: -x["total"]
        ),
    }


@router.get("/analytics/summary")
def analytics_summary(edition: Optional[int] = Query(None), db: Session = Depends(get_db), user: models.Staff = Depends(oauth2.require(Permission.CONVERTS_READ))):
    """The overview page is open to every role; counsellee figures are only included for roles that may see counsellees."""
    return summarise(db, _edition(db, edition), include_counsellees=has_permission(user.role, Permission.COUNSELLEES_READ))


@router.get("/analytics/compare")
def analytics_compare(editions: str = Query(..., description="Comma-separated years, e.g. 2024,2025,2026"), db: Session = Depends(get_db), _: models.Staff = Depends(oauth2.require(Permission.ANALYTICS_READ))):
    years = sorted({_edition(db, int(y)) for y in editions.split(",") if y.strip().isdigit()})[:10]
    return [summarise(db, y, include_counsellees=True) for y in years]


@router.get("/public/stats")
def public_stats(db: Session = Depends(get_db)):
    """Aggregate-only numbers the landing page may show."""
    from sqlalchemy import func

    return {
        "convertsFollowedUp": db.scalar(select(func.count()).select_from(models.Convert).where(models.Convert.follow_up_status != "new")),
        "counselled": db.scalar(select(func.count()).select_from(models.Counsellee).where(models.Counsellee.status != "pending")),
        "counsellors": db.scalar(select(func.count()).select_from(models.Staff).where(models.Staff.status == "active")),
    }


# ---- activity and exports --------------------------------------------------------


@router.get("/activity")
def activity(limit: int = Query(40, ge=1, le=200), db: Session = Depends(get_db), _: models.Staff = Depends(oauth2.require(Permission.ANALYTICS_READ))):
    rows = db.scalars(select(models.ActivityLog).order_by(models.ActivityLog.created_at.desc()).limit(limit))
    return [{"id": r.id, "at": r.created_at, "actor": r.actor, "action": r.action, "target": r.target, "edition": r.edition, "kind": r.kind} for r in rows]


class ExportIn(BaseModel):
    dataset: str = Field(pattern="^(converts|counsellees|counsellors|notifications)$")
    editions: list[int] = Field(default_factory=list, max_length=20)
    format: str = Field(pattern="^(csv|xlsx|json)$")
    rows: int = Field(ge=0, le=1_000_000)


@router.post("/exports", status_code=201)
def log_export(body: ExportIn, db: Session = Depends(get_db), actor: models.Staff = Depends(oauth2.require(Permission.EXPORTS_USE))):
    """Exports are built in the browser from data the user can already see; this records that one happened."""
    row = models.ExportLog(staff_id=actor.id, actor=actor.name, dataset=body.dataset, editions=body.editions, format=body.format, row_count=body.rows)
    db.add(row)
    db.add(models.ActivityLog(staff_id=actor.id, actor=actor.name, kind="export", action="exported", target=f"{body.rows} {body.dataset} ({body.format.upper()})"))
    db.commit()
    return {"id": row.id, "at": row.created_at, "by": row.actor, "dataset": row.dataset, "editions": row.editions, "format": row.format, "rows": row.row_count}


@router.get("/exports")
def list_exports(db: Session = Depends(get_db), _: models.Staff = Depends(oauth2.require(Permission.EXPORTS_USE))):
    rows = db.scalars(select(models.ExportLog).order_by(models.ExportLog.created_at.desc()).limit(50))
    return [{"id": r.id, "at": r.created_at, "by": r.actor, "dataset": r.dataset, "editions": r.editions, "format": r.format, "rows": r.row_count} for r in rows]
