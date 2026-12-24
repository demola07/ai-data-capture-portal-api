"""AI card reader: staff upload photos of paper response cards and Claude reads them."""
from datetime import datetime, timezone
from typing import Dict, List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from pydantic import BaseModel

from .. import models, oauth2
from ..database import get_db
from ..permissions import Permission
from ..services import ai_extraction, app_settings
from .app_settings import capture_must_be_on
from .records import _edition

router = APIRouter(prefix="/capture", tags=["Capture"])

VALID_TYPES = {"image/jpeg", "image/png", "image/webp", "application/pdf"}


class CapturedCard(BaseModel):
    """What the card reader returns for one card; the portal shows it for checking before saving."""
    name: Optional[str] = None
    gender: Optional[str] = None
    email: Optional[str] = None
    phone_number: Optional[str] = None
    date_of_birth: Optional[str] = None
    relationship_status: Optional[str] = None
    country: Optional[str] = None
    state: Optional[str] = None
    address: Optional[str] = None
    nearest_bus_stop: Optional[str] = None
    is_student: bool = False
    age_group: Optional[str] = None
    school: Optional[str] = None
    occupation: Optional[str] = None
    denomination: Optional[str] = None
    availability_for_follow_up: bool = True
    online: bool = False
    confidence: Dict[str, float] = {}


def _cards(n: int) -> str:
    return f"{n} card" if n == 1 else f"{n} cards"


def record_upload(db: Session, actor: models.Staff, edition: int, batch: Optional[str], cards: int, failed: int, model: str) -> None:
    """Count the upload, and keep everything dropped in one go on a single activity line."""
    upload = models.CaptureUpload(edition=edition, staff_id=actor.id, staff_name=actor.name, batch=batch, cards=cards, failed=failed, model=model)
    activity = None
    if batch:
        # The page sends a batch's cards three at a time: serialise them so they share one line
        db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:b))"), {"b": f"capture:{batch}"})
        earlier = db.scalar(
            select(models.CaptureUpload).where(models.CaptureUpload.batch == batch, models.CaptureUpload.staff_id == actor.id, models.CaptureUpload.activity_id.is_not(None)).limit(1)
        )
        activity = db.get(models.ActivityLog, earlier.activity_id) if earlier else None
    if activity is None:
        activity = models.ActivityLog(staff_id=actor.id, actor=actor.name, kind="capture", action="uploaded", target="", edition=edition)
        db.add(activity)
        db.flush()
    upload.activity_id = activity.id
    db.add(upload)
    db.flush()
    total, bad = db.execute(
        select(func.sum(models.CaptureUpload.cards), func.sum(models.CaptureUpload.failed)).where(models.CaptureUpload.activity_id == activity.id)
    ).one()
    activity.target = _cards(total) + (f" ({bad} couldn't be read)" if bad else "")
    activity.created_at = datetime.now(timezone.utc)
    db.commit()


@router.post("/extract", response_model=List[CapturedCard], dependencies=[Depends(capture_must_be_on)])
async def extract_data(
    files: List[UploadFile] = File(...),
    edition: Optional[int] = Form(None),
    batch: Optional[str] = Form(None, max_length=64),
    db: Session = Depends(get_db),
    actor: models.Staff = Depends(oauth2.require(Permission.CAPTURE_USE)),
):
    """Read uploaded card photos (JPEG, PNG, WEBP or PDF) with the Claude model chosen in Settings.

    Every upload is counted for the person who sent it. Cards that can't be read are left out;
    if none can be read, the first card's error is returned.
    """
    if not files:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No files uploaded")
    if len(files) > 40:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Send at most 40 cards at a time")
    for file in files:
        if file.content_type not in VALID_TYPES:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Invalid file type: {file.filename}. Only JPEG, PNG, WEBP and PDF are accepted.")

    # Database work runs off the event loop, and the connection goes back to the pool while
    # Claude reads the cards (which takes seconds), so a rush of uploads can't starve the pool.
    def prepare() -> tuple:
        year, model = _edition(db, edition), app_settings.capture_model(db)
        db.close()
        return year, model

    year, model = await run_in_threadpool(prepare)
    try:
        results = await ai_extraction.process_batch(files, model)
    except HTTPException:
        await run_in_threadpool(record_upload, db, actor, year, batch, len(files), len(files), model)
        raise
    read = [r for r in results if "error" not in r]
    await run_in_threadpool(record_upload, db, actor, year, batch, len(files), len(files) - len(read), model)
    if not read:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=results[0]["error"] if results else "Couldn't read the card.")
    return read


@router.get("/stats")
def capture_stats(edition: Optional[int] = Query(None), db: Session = Depends(get_db), _: models.Staff = Depends(oauth2.require(Permission.ANALYTICS_READ))):
    """Cards sent to the card reader this edition: in total, and by each person."""
    year = _edition(db, edition)
    U = models.CaptureUpload
    rows = db.execute(
        select(U.staff_name, func.sum(U.cards), func.sum(U.failed)).where(U.edition == year).group_by(U.staff_name).order_by(func.sum(U.cards).desc(), U.staff_name)
    ).all()
    people = [{"name": n, "cards": int(c or 0), "failed": int(f or 0)} for n, c, f in rows]
    return {"cards": sum(p["cards"] for p in people), "failed": sum(p["failed"] for p in people), "people": people}
