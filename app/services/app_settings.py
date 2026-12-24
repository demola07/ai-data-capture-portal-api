"""Portal-wide settings a super admin controls from the portal's Settings page.

Stored one row per key in `app_settings`; a key that was never saved falls back
to its default here, so a fresh database behaves sensibly.
"""
from typing import Any, Optional

from sqlalchemy.orm import Session

from .. import models
from ..config import settings

# Claude models the card reader may use, cheapest last. Prices are USD per
# million tokens (input / output), from Anthropic's published price list.
CAPTURE_MODELS: dict[str, dict[str, Any]] = {
    "claude-opus-5-6": {"label": "Claude Opus 5.6", "summary": "Most accurate on hard-to-read handwriting", "input_per_mtok": 4.0, "output_per_mtok": 20.0},
    "claude-sonnet-5-6": {"label": "Claude Sonnet 5.6", "summary": "Fast and accurate, about half the cost of Opus", "input_per_mtok": 2.0, "output_per_mtok": 10.0},
    "claude-haiku-5-5": {"label": "Claude Haiku 5.5", "summary": "Cheapest and fastest, fine for neat handwriting", "input_per_mtok": 0.10, "output_per_mtok": 0.50},
}


def _defaults() -> dict[str, Any]:
    model = settings.ANTHROPIC_MODEL if settings.ANTHROPIC_MODEL in CAPTURE_MODELS else "claude-opus-5-6"
    return {"capture_enabled": True, "capture_model": model}


def get_all(db: Session) -> dict[str, Any]:
    values = _defaults()
    for row in db.query(models.AppSetting).filter(models.AppSetting.key.in_(values.keys())):
        values[row.key] = row.value
    if values["capture_model"] not in CAPTURE_MODELS:  # a model we've since dropped
        values["capture_model"] = _defaults()["capture_model"]
    return values


def save(db: Session, changes: dict[str, Any], actor_name: Optional[str]) -> None:
    """Upsert the given keys. The caller validates values and commits."""
    for key, value in changes.items():
        row = db.get(models.AppSetting, key)
        if row is None:
            db.add(models.AppSetting(key=key, value=value, updated_by=actor_name))
        else:
            row.value, row.updated_by = value, actor_name


def capture_enabled(db: Session) -> bool:
    return bool(get_all(db)["capture_enabled"])


def capture_model(db: Session) -> str:
    return get_all(db)["capture_model"]
