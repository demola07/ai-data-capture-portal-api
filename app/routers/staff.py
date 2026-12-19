"""The counselling team: listing, approvals, roles, invites and setup links."""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models, oauth2
from ..config import settings
from ..database import get_db
from ..permissions import Permission
from ..staff_schemas import ApplicationIn, InviteIn, InviteOut, SetupLinkOut, StaffOut, StaffStatus, StaffUpdateIn
from ..utils.auth import Role
from ..utils.rate_limit import client_ip, public_form_limiter

router = APIRouter(tags=["Staff"])


def _get(db: Session, staff_id: int) -> models.Staff:
    staff = db.get(models.Staff, staff_id)
    if staff is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Staff member not found")
    return staff


def _setup_link(staff: models.Staff) -> SetupLinkOut:
    token, token_hash, expires = oauth2.new_setup_token()
    staff.setup_token_hash = token_hash
    staff.setup_token_expires_at = expires
    return SetupLinkOut(url=f"{settings.PUBLIC_SITE_URL.rstrip('/')}/setup-password?token={token}", expires_at=expires)


def _valid_editions(db: Session, years: list[int]) -> list[int]:
    known = set(db.scalars(select(models.Edition.year).where(models.Edition.year.in_(years))))
    unknown = sorted(set(years) - known)
    if unknown:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"Unknown editions: {unknown}")
    return sorted(set(years))


@router.get("/staff", response_model=list[StaffOut])
def list_staff(
    status_filter: Optional[StaffStatus] = None,
    edition: Optional[int] = None,
    db: Session = Depends(get_db),
    _: models.Staff = Depends(oauth2.require(Permission.TEAM_READ)),
):
    q = select(models.Staff).order_by(models.Staff.name)
    if status_filter:
        q = q.where(models.Staff.status == status_filter)
    if edition:
        q = q.where(models.Staff.editions.any(models.StaffEdition.edition == edition))
    return [StaffOut.of(s) for s in db.scalars(q)]


@router.get("/staff/{staff_id}", response_model=StaffOut)
def get_staff(staff_id: int, db: Session = Depends(get_db), _: models.Staff = Depends(oauth2.require(Permission.TEAM_READ))):
    return StaffOut.of(_get(db, staff_id))


@router.patch("/staff/{staff_id}", response_model=StaffOut)
def update_staff(
    staff_id: int,
    body: StaffUpdateIn,
    db: Session = Depends(get_db),
    current_user: models.Staff = Depends(oauth2.require(Permission.ACCESS_MANAGE)),
):
    staff = _get(db, staff_id)
    changes = body.model_dump(exclude_unset=True)
    if staff.id == current_user.id and ({"role", "status"} & changes.keys()):
        # Stops a super admin locking themselves (and possibly everyone) out
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="You can't change your own role or status.")

    if "editions" in changes:
        years = _valid_editions(db, changes.pop("editions") or [])
        staff.editions = [models.StaffEdition(edition=y) for y in years]
    revoke = ("role" in changes and changes["role"] != staff.role) or changes.get("status") == "deactivated"
    for key, value in changes.items():
        setattr(staff, key, value)
    if revoke:
        staff.token_version += 1  # signs them out so the change applies at once
    db.commit()
    db.refresh(staff)
    return StaffOut.of(staff)


@router.post("/staff/invite", status_code=status.HTTP_201_CREATED, response_model=InviteOut)
def invite_staff(body: InviteIn, db: Session = Depends(get_db), _: models.Staff = Depends(oauth2.require(Permission.ACCESS_MANAGE))):
    email = body.email.lower()
    if db.scalar(select(models.Staff.id).where(models.Staff.email == email)):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Someone with this email is already on the team.")
    staff = models.Staff(name=body.name.strip(), email=email, role=body.role, status="active")
    staff.editions = [models.StaffEdition(edition=settings.CURRENT_EDITION)]
    link = _setup_link(staff)
    db.add(staff)
    db.commit()
    db.refresh(staff)
    return InviteOut(staff=StaffOut.of(staff), setup_link=link)


@router.post("/staff/{staff_id}/setup-link", response_model=SetupLinkOut)
def create_setup_link(staff_id: int, db: Session = Depends(get_db), _: models.Staff = Depends(oauth2.require(Permission.ACCESS_MANAGE))):
    """A one-time link (valid for SETUP_LINK_TTL_HOURS) that lets the person set or reset their password."""
    staff = _get(db, staff_id)
    if staff.status != "active":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Approve the account before sending a setup link.")
    link = _setup_link(staff)
    db.commit()
    return link


@router.post("/public/counsellor-applications", status_code=status.HTTP_202_ACCEPTED)
def apply_to_serve(body: ApplicationIn, request: Request, db: Session = Depends(get_db)):
    """Public 'join the counselling team' form. Always answers the same way, so it can't be used to test which emails exist."""
    public_form_limiter.check(f"apply:{client_ip(request)}")
    email = body.email.lower()
    if not db.scalar(select(models.Staff.id).where(models.Staff.email == email)):
        staff = models.Staff(**body.model_dump(exclude={"email"}), email=email, role=Role.USER, status="pending")
        staff.editions = [models.StaffEdition(edition=settings.CURRENT_EDITION)]
        db.add(staff)
        db.commit()
    return {"status": "received"}
