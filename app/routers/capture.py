"""AI card reader: staff upload photos of paper response cards and Claude reads them."""
from typing import Dict, List

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from sqlalchemy.orm import Session

from .. import models, oauth2, schemas
from ..database import get_db
from ..permissions import Permission
from ..services import ai_extraction, app_settings
from .app_settings import capture_must_be_on

router = APIRouter(prefix="/capture", tags=["Capture"])

VALID_TYPES = {"image/jpeg", "image/png", "image/webp", "application/pdf"}


class CapturedCard(schemas.ConvertBase):
    confidence: Dict[str, float] = {}


@router.post("/extract", response_model=List[CapturedCard], dependencies=[Depends(capture_must_be_on)])
async def extract_data(
    files: List[UploadFile] = File(...),
    db: Session = Depends(get_db),
    _: models.Staff = Depends(oauth2.require(Permission.CAPTURE_USE)),
):
    """Read uploaded card photos (JPEG, PNG, WEBP or PDF) with the Claude model chosen in Settings.

    Cards that can't be read are left out; if none can be read, the first card's error is returned.
    """
    if not files:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No files uploaded")
    if len(files) > 40:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Send at most 40 cards at a time")
    for file in files:
        if file.content_type not in VALID_TYPES:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Invalid file type: {file.filename}. Only JPEG, PNG, WEBP and PDF are accepted.")

    results = await ai_extraction.process_batch(files, app_settings.capture_model(db))
    read = [r for r in results if "error" not in r]
    if not read:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=results[0]["error"] if results else "Couldn't read the card.")
    return read
