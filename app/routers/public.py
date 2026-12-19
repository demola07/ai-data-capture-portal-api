"""Forms on the public website: new believers and counselling requests. Rate-limited, no sign-in."""
from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.orm import Session

from .. import models
from ..database import get_db
from ..records_schemas import CounselleeIn, PublicCounsellingIn, PublicCounsellingOut, PublicNewBelieverIn
from ..services.records import log_activity, note
from ..utils.rate_limit import client_ip, public_form_limiter
from .records import _edition, new_counsellee

router = APIRouter(prefix="/public", tags=["Public forms"])


@router.post("/new-believers", status_code=status.HTTP_202_ACCEPTED)
def new_believer(body: PublicNewBelieverIn, request: Request, db: Session = Depends(get_db)):
    public_form_limiter.check(f"convert:{client_ip(request)}")
    row = models.Convert(**body.model_dump(), edition=_edition(db, None), follow_up_status="new", source="web-form")
    row.notes.append(note(None, "created", "Submitted via the website", author="Website"))
    db.add(row)
    log_activity(db, None, "create", "registered as a new believer:", body.name, row.edition)
    db.commit()
    # Nothing about the stored record is echoed back
    return {"status": "received", "first_name": body.name.split()[0]}


@router.post("/counselling-requests", status_code=status.HTTP_201_CREATED, response_model=PublicCounsellingOut)
def counselling_request(body: PublicCounsellingIn, request: Request, db: Session = Depends(get_db)):
    public_form_limiter.check(f"counsel:{client_ip(request)}")
    data = body.model_dump(exclude={"consent"})
    row = new_counsellee(db, CounselleeIn(**data, source="web-form"), None, author="Website")
    log_activity(db, None, "create", "requested counselling:", row.reference, row.edition)
    db.commit()
    return PublicCounsellingOut(reference=row.reference, first_name=body.name.split()[0], phone_number=body.phone_number, preferred_mode=body.preferred_mode)
