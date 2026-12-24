"""
The portal's data assistant: admins ask questions in plain words and Claude
answers from the database.

Claude never writes SQL. It calls a few read-only tools below, each built from
whitelisted columns, so it can count, group and list records but can't change
anything or reach other tables. Tool results leave out phone numbers, emails,
addresses and what people wrote (counselling reasons, session reports), so
none of that is sent to the model.
"""
from __future__ import annotations

import json
import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable
from zoneinfo import ZoneInfo

import anthropic
from fastapi import HTTPException
from sqlalchemy import and_, case, func, select
from sqlalchemy.orm import Session

from .. import models
from ..config import settings

log = logging.getLogger(__name__)
LAGOS = ZoneInfo("Africa/Lagos")
MAX_TURNS = 8  # tool rounds per question


class ToolError(Exception):
    """A bad tool call; the message goes back to Claude so it can fix the call."""


# ---- what Claude may filter and group by ------------------------------------------

_PERSON = ["gender", "age_group", "state", "country", "denomination", "relationship_status", "source", "is_student", "occupation"]
_COLUMNS = {
    "convert": [*_PERSON, "follow_up_status", "online", "availability_for_follow_up"],
    "counsellee": [*_PERSON, "status", "urgency", "preferred_mode"],
}
_MODEL = {"convert": models.Convert, "counsellee": models.Counsellee}
_EXTRA_FILTERS = ["assigned_to", "created_from", "created_to", "name_contains", "topic", "has_report", "has_phone", "has_email"]
_GROUPS = {k: [*cols, "assigned_to", "day", *(["topic"] if k == "counsellee" else [])] for k, cols in _COLUMNS.items()}


def _date(value: Any, field: str) -> date:
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError as e:
        raise ToolError(f"{field} must be a date like 2026-12-27") from e


def _lagos_midnight(d: date) -> datetime:
    return datetime(d.year, d.month, d.day, tzinfo=LAGOS)


def _conditions(kind: str, edition: int, filters: dict | None) -> list:
    m = _MODEL[kind]
    out = [m.edition == edition]
    for key, value in (filters or {}).items():
        if value is None or value == "":
            continue
        if key in _COLUMNS[kind]:
            col = getattr(m, key)
            if isinstance(value, bool):
                out.append(func.coalesce(col, False) == value)
            elif isinstance(value, list):
                out.append(func.lower(col).in_([str(v).lower() for v in value]))
            else:
                out.append(func.lower(col) == str(value).lower())
        elif key == "assigned_to":
            if str(value).lower() in ("unassigned", "none", "nobody"):
                out.append(m.assigned_to.is_(None))
            elif str(value).lower() in ("assigned", "any"):
                out.append(m.assigned_to.is_not(None))
            else:
                out.append(m.assigned_to.in_(select(models.Staff.id).where(models.Staff.name.ilike(f"%{value}%"))))
        elif key == "created_from":
            out.append(m.created_at >= _lagos_midnight(_date(value, key)))
        elif key == "created_to":
            out.append(m.created_at < _lagos_midnight(_date(value, key) + timedelta(days=1)))
        elif key == "name_contains":
            out.append(m.name.ilike(f"%{value}%"))
        elif key == "has_phone":
            out.append(and_(m.phone_number.is_not(None), m.phone_number != "") if value else func.coalesce(m.phone_number, "") == "")
        elif key == "has_email":
            out.append(and_(m.email.is_not(None), m.email != "") if value else func.coalesce(m.email, "") == "")
        elif key == "topic" and kind == "counsellee":
            out.append(m.topics.any(str(value)))
        elif key == "has_report" and kind == "counsellee":
            out.append(m.session_report.is_not(None) if value else m.session_report.is_(None))
        else:
            raise ToolError(f"'{key}' isn't a filter for {kind}s. Use one of: {', '.join(_COLUMNS[kind] + _EXTRA_FILTERS)}")
    return out


def _edition(db: Session, edition: Any) -> int:
    year = int(edition) if edition else settings.CURRENT_EDITION
    if not db.get(models.Edition, year):
        raise ToolError(f"There's no YMR {year} edition. Call list_editions to see them.")
    return year


def _staff_names(db: Session) -> dict[int, str]:
    return dict(db.execute(select(models.Staff.id, models.Staff.name)).all())


def _tally(rows) -> dict:
    return {str(k) if k is not None else "(blank)": n for k, n in rows}


# ---- tools ----------------------------------------------------------------------


def list_editions(db: Session, **_) -> dict:
    conv = dict(db.execute(select(models.Convert.edition, func.count()).group_by(models.Convert.edition)).all())
    cou = dict(db.execute(select(models.Counsellee.edition, func.count()).group_by(models.Counsellee.edition)).all())
    eds = db.scalars(select(models.Edition).order_by(models.Edition.year)).all()
    return {
        "editions": [
            {"year": e.year, "number": e.number, "theme": e.theme, "dates": f"{e.starts_on} to {e.ends_on}", "current": e.is_current, "converts": conv.get(e.year, 0), "counsellees": cou.get(e.year, 0)}
            for e in eds
        ]
    }


def edition_overview(db: Session, edition: Any = None, **_) -> dict:
    year = _edition(db, edition)
    C, K = models.Convert, models.Counsellee
    today = _lagos_midnight(datetime.now(LAGOS).date())
    team = db.scalar(
        select(func.count()).select_from(models.StaffEdition).join(models.Staff, models.Staff.id == models.StaffEdition.staff_id).where(models.StaffEdition.edition == year, models.Staff.status == "active")
    )
    return {
        "edition": year,
        "converts": {
            "total": db.scalar(select(func.count()).where(C.edition == year)),
            "added_today": db.scalar(select(func.count()).where(C.edition == year, C.created_at >= today)),
            "by_follow_up_status": _tally(db.execute(select(C.follow_up_status, func.count()).where(C.edition == year).group_by(C.follow_up_status)).all()),
            "online_vs_in_person": _tally(db.execute(select(C.online, func.count()).where(C.edition == year).group_by(C.online)).all()),
            "unassigned": db.scalar(select(func.count()).where(C.edition == year, C.assigned_to.is_(None))),
            "by_source": _tally(db.execute(select(C.source, func.count()).where(C.edition == year).group_by(C.source)).all()),
        },
        "counsellees": {
            "total": db.scalar(select(func.count()).where(K.edition == year)),
            "added_today": db.scalar(select(func.count()).where(K.edition == year, K.created_at >= today)),
            "by_status": _tally(db.execute(select(K.status, func.count()).where(K.edition == year).group_by(K.status)).all()),
            "by_urgency": _tally(db.execute(select(K.urgency, func.count()).where(K.edition == year).group_by(K.urgency)).all()),
            "unassigned": db.scalar(select(func.count()).where(K.edition == year, K.assigned_to.is_(None))),
            "unassigned_high_urgency": db.scalar(select(func.count()).where(K.edition == year, K.assigned_to.is_(None), K.urgency == "high")),
            "session_reports_written": db.scalar(select(func.count()).where(K.edition == year, K.session_report.is_not(None))),
        },
        "active_team_members": team,
    }


def count_records(db: Session, kind: str, edition: Any = None, filters: dict | None = None, group_by: str | None = None, **_) -> dict:
    if kind not in _MODEL:
        raise ToolError("kind must be 'convert' or 'counsellee'")
    year = _edition(db, edition)
    m = _MODEL[kind]
    where = _conditions(kind, year, filters)
    total = db.scalar(select(func.count()).select_from(m).where(*where))
    if not group_by:
        return {"edition": year, "kind": kind, "filters": filters or {}, "count": total}
    if group_by not in _GROUPS[kind]:
        raise ToolError(f"Can't group {kind}s by '{group_by}'. Use one of: {', '.join(_GROUPS[kind])}")
    if group_by == "assigned_to":
        rows = db.execute(select(models.Staff.name, func.count()).select_from(m).outerjoin(models.Staff, models.Staff.id == m.assigned_to).where(*where).group_by(models.Staff.name)).all()
        groups = {(k or "Unassigned"): n for k, n in rows}
    elif group_by == "day":
        day = func.date(func.timezone("Africa/Lagos", m.created_at))
        groups = {str(k): n for k, n in db.execute(select(day, func.count()).where(*where).group_by(day).order_by(day)).all()}
    elif group_by == "topic":
        sub = select(func.unnest(m.topics).label("topic")).where(*where).subquery()
        groups = _tally(db.execute(select(sub.c.topic, func.count()).group_by(sub.c.topic)).all())
    else:
        col = getattr(m, group_by)
        groups = _tally(db.execute(select(col, func.count()).where(*where).group_by(col)).all())
    if group_by != "day":
        groups = dict(sorted(groups.items(), key=lambda kv: -kv[1]))
    if len(groups) > 60:
        rest = sum(list(groups.values())[60:])
        groups = dict(list(groups.items())[:60]) | {"(all others)": rest}
    return {"edition": year, "kind": kind, "filters": filters or {}, "group_by": group_by, "total": total, "groups": groups}


def list_records(db: Session, kind: str, edition: Any = None, filters: dict | None = None, sort: str = "newest", limit: int = 15, **_) -> dict:
    if kind not in _MODEL:
        raise ToolError("kind must be 'convert' or 'counsellee'")
    year = _edition(db, edition)
    m = _MODEL[kind]
    limit = max(1, min(int(limit or 15), 30))
    where = _conditions(kind, year, filters)
    order = {
        "newest": [m.created_at.desc()],
        "oldest": [m.created_at.asc()],
        "name": [m.name.asc()],
    }.get(sort)
    if kind == "counsellee" and sort == "urgency":
        order = [case({"high": 0, "medium": 1, "low": 2}, value=m.urgency, else_=3), m.created_at.asc()]
    if order is None:
        raise ToolError("sort must be newest, oldest, name" + (" or urgency" if kind == "counsellee" else ""))
    rows = db.scalars(select(m).where(*where).order_by(*order).limit(limit)).all()
    total = db.scalar(select(func.count()).select_from(m).where(*where))
    names = _staff_names(db)

    def common(r) -> dict:
        return {
            "name": r.name,
            "gender": r.gender,
            "age_group": r.age_group,
            "state": r.state,
            "country": r.country,
            "church": r.denomination,
            "assigned_to": names.get(r.assigned_to) if r.assigned_to else None,
            "source": r.source,
            "added": r.created_at.astimezone(LAGOS).strftime("%Y-%m-%d %H:%M"),
        }

    if kind == "convert":
        out = [common(r) | {"follow_up_status": r.follow_up_status, "online": r.online, "open_to_follow_up": r.availability_for_follow_up} for r in rows]
    else:
        out = [
            common(r)
            | {
                "reference": r.reference,
                "topics": r.topics,
                "urgency": r.urgency,
                "status": r.status,
                "meet_by": r.preferred_mode,
                "session_at": r.session_at.astimezone(LAGOS).strftime("%Y-%m-%d %H:%M") if r.session_at else None,
                "has_session_report": bool(r.session_report),
            }
            for r in rows
        ]
    return {"edition": year, "kind": kind, "filters": filters or {}, "total_matching": total, "showing": len(out), "records": out}


def team_caseload(db: Session, edition: Any = None, **_) -> dict:
    year = _edition(db, edition)
    C, K, S = models.Convert, models.Counsellee, models.Staff
    team = db.execute(
        select(S.id, S.name, S.role, S.specialties).join(models.StaffEdition, models.StaffEdition.staff_id == S.id).where(models.StaffEdition.edition == year, S.status == "active").order_by(S.name)
    ).all()
    by_status: dict[int, dict] = {}
    for sid, st, n in db.execute(select(K.assigned_to, K.status, func.count()).where(K.edition == year, K.assigned_to.is_not(None)).group_by(K.assigned_to, K.status)).all():
        by_status.setdefault(sid, {})[st] = n
    reports = dict(db.execute(select(K.assigned_to, func.count()).where(K.edition == year, K.session_report.is_not(None)).group_by(K.assigned_to)).all())
    converts = dict(db.execute(select(C.assigned_to, func.count()).where(C.edition == year, C.assigned_to.is_not(None)).group_by(C.assigned_to)).all())
    return {
        "edition": year,
        "team": [
            {
                "name": name,
                "role": {"user": "counsellor", "admin": "admin", "super-admin": "super admin"}.get(str(getattr(role, "value", role)), str(role)),
                "specialties": specialties or [],
                "counsellees_by_status": by_status.get(sid, {}),
                "counsellees_total": sum(by_status.get(sid, {}).values()),
                "session_reports_written": reports.get(sid, 0),
                "converts_assigned": converts.get(sid, 0),
            }
            for sid, name, role, specialties in team
        ],
    }


def recent_activity(db: Session, edition: Any = None, days: int = 7, **_) -> dict:
    year = _edition(db, edition)
    days = max(1, min(int(days or 7), 60))
    A = models.ActivityLog
    since = datetime.now(timezone.utc) - timedelta(days=days)
    where = [A.created_at >= since, (A.edition == year) | A.edition.is_(None)]
    latest = db.scalars(select(A).where(*where).order_by(A.created_at.desc()).limit(20)).all()
    return {
        "edition": year,
        "days": days,
        "by_kind": _tally(db.execute(select(A.kind, func.count()).where(*where).group_by(A.kind)).all()),
        "by_person": dict(sorted(_tally(db.execute(select(A.actor, func.count()).where(*where).group_by(A.actor)).all()).items(), key=lambda kv: -kv[1])[:15]),
        "latest": [{"at": a.created_at.astimezone(LAGOS).strftime("%Y-%m-%d %H:%M"), "who": a.actor, "did": f"{a.action} {a.target}"} for a in latest],
    }


_FILTERS_SCHEMA = {
    "type": "object",
    "description": (
        "Optional filters, all combined with AND. Text matches ignore case. "
        f"Converts: {', '.join(_COLUMNS['convert'])}. Counsellees: {', '.join(_COLUMNS['counsellee'])}. "
        "Both: assigned_to (a counsellor's name, or 'unassigned' / 'assigned'), created_from and created_to (YYYY-MM-DD, Lagos time, inclusive), "
        "name_contains, has_phone, has_email (true/false). Counsellees only: topic (one listed topic), has_report (true/false). "
        "A list value matches any of its items."
    ),
}
_EDITION = {"type": "integer", "description": "YMR edition year, e.g. 2026. Defaults to the current edition."}
_KIND = {"type": "string", "enum": ["convert", "counsellee"]}

TOOLS: list[dict] = [
    {
        "name": "edition_overview",
        "description": "Headline numbers for one edition: converts and counsellees by status, today's additions, unassigned, urgent, session reports, team size. Start here for broad questions.",
        "input_schema": {"type": "object", "properties": {"edition": _EDITION}},
    },
    {
        "name": "count_records",
        "description": "Count converts or counsellees matching filters, optionally grouped by a field (e.g. state, gender, follow_up_status, status, urgency, topic, assigned_to, day, denomination, age_group, source).",
        "input_schema": {
            "type": "object",
            "properties": {"kind": _KIND, "edition": _EDITION, "filters": _FILTERS_SCHEMA, "group_by": {"type": "string"}},
            "required": ["kind"],
        },
    },
    {
        "name": "list_records",
        "description": "List up to 30 converts or counsellees matching filters, with their status, counsellor and other non-contact details. Never includes phone numbers, emails, addresses, or what people wrote.",
        "input_schema": {
            "type": "object",
            "properties": {
                "kind": _KIND,
                "edition": _EDITION,
                "filters": _FILTERS_SCHEMA,
                "sort": {"type": "string", "enum": ["newest", "oldest", "name", "urgency"], "description": "urgency is for counsellees: high first"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 30},
            },
            "required": ["kind"],
        },
    },
    {
        "name": "team_caseload",
        "description": "Each active team member on an edition: role, specialties, counsellees assigned by status, session reports written, converts assigned.",
        "input_schema": {"type": "object", "properties": {"edition": _EDITION}},
    },
    {
        "name": "recent_activity",
        "description": "What the team did in the portal over the last N days: counts by kind of action and by person, plus the latest 20 actions.",
        "input_schema": {"type": "object", "properties": {"edition": _EDITION, "days": {"type": "integer", "minimum": 1, "maximum": 60}}},
    },
    {
        "name": "list_editions",
        "description": "Every YMR edition with its theme, dates and how many converts and counsellees it has. Use for comparisons across years.",
        "input_schema": {"type": "object", "properties": {}},
    },
]
_HANDLERS: dict[str, Callable[..., dict]] = {
    "edition_overview": edition_overview,
    "count_records": count_records,
    "list_records": list_records,
    "team_caseload": team_caseload,
    "recent_activity": recent_activity,
    "list_editions": list_editions,
}


def run_tool(db: Session, name: str, args: dict) -> dict:
    handler = _HANDLERS.get(name)
    if handler is None:
        raise ToolError(f"No tool called {name}")
    return handler(db, **(args or {}))


def _system(db: Session) -> str:
    now = datetime.now(LAGOS)
    current = db.get(models.Edition, settings.CURRENT_EDITION)
    edition = f"YMR {current.year} ({current.theme}, {current.starts_on:%d %b} to {current.ends_on:%d %b %Y})" if current else f"YMR {settings.CURRENT_EDITION}"
    return f"""You answer questions from the YMR (Young Ministers Retreat) Counselling & Follow-up team about their portal's data. Today is {now:%A %d %B %Y}, {now:%H:%M} in Lagos. The current edition is {edition}; questions are about it unless they name another year.

The data:
- Converts: people who gave their lives to Christ at YMR (at Redemption City or watching online). follow_up_status is new, contacted, connected, discipled or unreachable. They come from paper cards read by AI capture (source form-upload), the website form (web-form), typing in (manual) or old imports.
- Counsellees: people who asked for counselling. status is pending, assigned, in-session, follow-up or resolved; urgency is low, medium or high; topics are chosen by them or picked up from their request. Each has a reference like 26CT-AB12.
- The team: counsellors and admins, each assigned to editions. Counsellors write a session report after meeting a counsellee.

How to answer:
- Get every number from the tools; never guess or estimate one. If the tools can't answer, say so plainly and suggest what the portal page or export would show.
- Use as few tool calls as you need. Prefer counts and groupings; list individual people only when asked.
- Answer briefly in plain text: a direct answer first, then a few short lines or a "- " list if it helps. No tables, no headings, no markdown bold. Name the edition the numbers are from.
- You can't see phone numbers, emails, addresses, counselling reasons or session reports, and you can't change anything. If asked, say so and point them to the person's record in the portal.
- Be warm and to the point; these are ministry volunteers, not analysts."""


def _plain(block: Any) -> dict:
    """A response content block as the plain dict the API accepts back, unchanged."""
    if isinstance(block, dict):
        return block
    return block.model_dump(mode="json", by_alias=True, exclude_none=True)


def ask(db: Session, history: list[dict], model: str | None = None) -> dict:
    """Answer the latest question in `history` (plain user/assistant text turns)."""
    if not settings.ANTHROPIC_API_KEY:
        raise HTTPException(status_code=503, detail="The assistant isn't set up yet: the server has no Claude API key.")
    client = anthropic.Anthropic(api_key=settings.ANTHROPIC_API_KEY, timeout=120, max_retries=2)
    messages: list[dict] = [{"role": m["role"], "content": m["content"]} for m in history]
    system = _system(db)
    used: list[str] = []
    for _ in range(MAX_TURNS):
        try:
            msg = client.messages.create(
                model=model or settings.ASSISTANT_MODEL,
                max_tokens=4000,
                system=system,
                tools=TOOLS,
                messages=messages,
                output_config={"effort": "medium"},
            )
        except anthropic.APIStatusError as e:
            log.warning("assistant: Claude returned %s", e.status_code)
            raise HTTPException(status_code=502, detail=f"Claude couldn't answer just now ({e.status_code}). Try again in a moment.") from e
        except anthropic.APIConnectionError as e:
            raise HTTPException(status_code=502, detail="Couldn't reach Claude. Check the connection and try again.") from e

        text = "\n\n".join(b.text for b in msg.content if b.type == "text").strip()
        if msg.stop_reason == "refusal":
            return {"reply": "I can't help with that one. Try asking about counts, statuses or who is assigned.", "tools": used}
        if msg.stop_reason != "tool_use":
            if msg.stop_reason == "max_tokens":
                text += "\n\n(That answer was cut short. Ask a narrower question for the rest.)"
            return {"reply": text or "I couldn't find an answer to that.", "tools": used}

        # Run every tool Claude asked for, then hand the results back. Send its
        # turn back as plain dicts: this SDK version can't re-serialize its own
        # response objects (pydantic by_alias=None error).
        messages.append({"role": "assistant", "content": [_plain(b) for b in msg.content]})
        results = []
        for block in msg.content:
            if block.type != "tool_use":
                continue
            used.append(block.name)
            try:
                result = json.dumps(run_tool(db, block.name, dict(block.input or {})), default=str)
                results.append({"type": "tool_result", "tool_use_id": block.id, "content": result})
            except (ToolError, TypeError, ValueError) as e:
                results.append({"type": "tool_result", "tool_use_id": block.id, "content": f"Error: {e}", "is_error": True})
        messages.append({"role": "user", "content": results})

    return {"reply": "That needed more lookups than I can do in one go. Try splitting it into smaller questions.", "tools": used}
