"""Portal settings a super admin controls: AI data capture on/off and the card-reader model."""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from .. import models, oauth2
from ..database import get_db
from ..permissions import Permission
from ..services import app_settings
from ..services.records import log_activity

router = APIRouter(tags=["Settings"])

CAPTURE_OFF = "AI data capture is turned off. A super admin can turn it back on in Settings."


class CaptureModelOut(BaseModel):
    id: str
    label: str
    summary: str
    input_per_mtok: float
    output_per_mtok: float


class SettingsOut(BaseModel):
    capture_enabled: bool
    capture_model: str
    capture_models: list[CaptureModelOut]


class SettingsUpdate(BaseModel):
    capture_enabled: Optional[bool] = None
    capture_model: Optional[str] = None


def _out(db: Session) -> SettingsOut:
    values = app_settings.get_all(db)
    return SettingsOut(
        capture_enabled=values["capture_enabled"],
        capture_model=values["capture_model"],
        capture_models=[CaptureModelOut(id=k, **v) for k, v in app_settings.CAPTURE_MODELS.items()],
    )


def capture_must_be_on(db: Session = Depends(get_db)) -> None:
    """Route dependency for AI capture and saving captured forms."""
    if not app_settings.capture_enabled(db):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=CAPTURE_OFF)


@router.get("/settings", response_model=SettingsOut)
def read_settings(db: Session = Depends(get_db), _: models.Staff = Depends(oauth2.get_current_user)):
    """Any signed-in staff member can read these: the capture page needs to know if it's on."""
    return _out(db)


@router.patch("/settings", response_model=SettingsOut)
def update_settings(body: SettingsUpdate, db: Session = Depends(get_db), actor: models.Staff = Depends(oauth2.require(Permission.ACCESS_MANAGE))):
    changes = body.model_dump(exclude_none=True)
    if "capture_model" in changes and changes["capture_model"] not in app_settings.CAPTURE_MODELS:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Pick one of the listed Claude models.")
    before = app_settings.get_all(db)
    changes = {k: v for k, v in changes.items() if before.get(k) != v}
    if changes:
        app_settings.save(db, changes, actor.name)
        if "capture_enabled" in changes:
            log_activity(db, actor, "access", "turned on" if changes["capture_enabled"] else "turned off", "AI data capture")
        if "capture_model" in changes:
            label = app_settings.CAPTURE_MODELS[changes["capture_model"]]["label"]
            log_activity(db, actor, "access", f"set the card reader to {label} for", "AI data capture")
        db.commit()
    return _out(db)
