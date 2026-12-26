"""Sign-in, sign-up (pending approval), password change and one-time setup links."""
from datetime import datetime, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, status
from fastapi.security.oauth2 import OAuth2PasswordRequestForm
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models, oauth2, utils
from ..config import settings
from ..database import get_db
from ..services import mailer
from ..services.records import log_activity
from ..staff_schemas import ChangePasswordIn, ForgotPasswordIn, LoginResponse, SetupPasswordIn, SetupPasswordOut, SignupIn, SignupOut, StaffOut
from ..utils.rate_limit import client_ip, login_limiter, public_form_limiter

router = APIRouter(tags=["Authentication"])

# A real bcrypt hash, so a login for an unknown email costs the same time as a wrong password
_DUMMY_HASH = utils.hash("not-a-real-password-for-timing")


def _login_response(staff: models.Staff) -> LoginResponse:
    token, expires = oauth2.create_access_token(staff)
    return LoginResponse(access_token=token, expires_at=expires, user=StaffOut.of(staff))


@router.post("/login", response_model=LoginResponse)
def login(request: Request, form: OAuth2PasswordRequestForm = Depends(), db: Session = Depends(get_db)):
    email = form.username.strip().lower()
    login_limiter.check(f"{client_ip(request)}:{email}")

    staff = db.scalar(select(models.Staff).where(models.Staff.email == email))
    ok = utils.verify(form.password, staff.password if staff and staff.password else _DUMMY_HASH)
    if not staff or not staff.password or not ok:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="That email and password don't match our records.")
    # Only reveal the account state once the password is proven
    if staff.status == "pending":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Your account is awaiting approval by a super admin.")
    if staff.status == "deactivated":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This account has been deactivated. Contact the team lead.")

    staff.last_active_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(staff)
    return _login_response(staff)


@router.get("/auth/me", response_model=StaffOut)
def me(current_user: models.Staff = Depends(oauth2.get_current_user)):
    return StaffOut.of(current_user)


# Profile fields the public join form may update on an existing account. Never
# the email, password, role or approval status.
_SIGNUP_PROFILE_FIELDS = ("name", "phone_number", "gender", "state", "country", "denomination", "years_of_experience", "has_certification", "specialties", "will_attend", "nationality", "attending_briefing")
# Left as they are when the form doesn't send them (the briefing question goes away once it's over)
_KEEP_IF_MISSING = ("nationality", "attending_briefing")


def _apply_profile(staff: models.Staff, body: SignupIn) -> None:
    for key, value in body.model_dump(include=set(_SIGNUP_PROFILE_FIELDS)).items():
        if value is None and key in _KEEP_IF_MISSING:
            continue
        if key == "name":
            value = value.strip()
        setattr(staff, key, value)


@router.post("/auth/signup", status_code=status.HTTP_201_CREATED, response_model=SignupOut)
def signup(body: SignupIn, request: Request, background: BackgroundTasks, db: Session = Depends(get_db)):
    """
    Join the counselling team. One account per email, never a duplicate:

    - new email: a pending counsellor (`user`) who signs in with this password
      once a super admin approves them
    - an application still waiting for approval: its details are updated (the
      password too only if none was set yet); it stays pending
    - an approved account (e.g. someone who served last year): its details are
      updated and it joins this edition's team. The password, role and approval
      are untouched, so knowing someone's email can't take over their account;
      the email on file is told, so the owner hears about any change.
    """
    public_form_limiter.check(f"signup:{client_ip(request)}")
    email = body.email.lower()
    staff = db.scalar(select(models.Staff).where(models.Staff.email == email))
    first = body.name.strip().split()[0]

    if staff is None:
        staff = models.Staff(email=email, password=utils.hash(body.password), role=utils.Role.USER, status="pending")  # role never taken from the request
        _apply_profile(staff, body)
        staff.editions = [models.StaffEdition(edition=settings.CURRENT_EDITION)]
        db.add(staff)
        outcome = "pending"
    elif staff.status == "pending":
        _apply_profile(staff, body)
        if not staff.password:
            staff.password = utils.hash(body.password)
        staff.join_edition(settings.CURRENT_EDITION)
        outcome = "pending"
    elif staff.status == "active":
        _apply_profile(staff, body)
        staff.join_edition(settings.CURRENT_EDITION)
        outcome = "returning"
    else:
        # Deactivated by an admin: keep the record, record the new details, don't reactivate
        _apply_profile(staff, body)
        outcome = "pending"
    if outcome == "returning":
        log_activity(db, None, "update", "rejoined the counselling team:", staff.name, settings.CURRENT_EDITION)
    else:
        log_activity(db, None, "create", "applied to the counselling team:", staff.name, settings.CURRENT_EDITION)
    db.commit()

    if outcome == "returning":
        site = settings.PUBLIC_SITE_URL.rstrip("/")
        background.add_task(mailer.send_welcome_back, staff.email, staff.name, f"{site}/login")
    elif staff.status == "pending":
        background.add_task(mailer.send_application_received, staff.email, staff.name)
    return SignupOut(status=outcome, first_name=first)


@router.post("/auth/change-password", response_model=LoginResponse)
def change_password(body: ChangePasswordIn, current_user: models.Staff = Depends(oauth2.get_current_user), db: Session = Depends(get_db)):
    if not current_user.password or not utils.verify(body.current_password, current_user.password):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Your current password is incorrect.")
    current_user.password = utils.hash(body.new_password)
    current_user.token_version += 1  # signs out every other device
    db.commit()
    db.refresh(current_user)
    return _login_response(current_user)


@router.post("/auth/forgot-password", status_code=status.HTTP_202_ACCEPTED)
def forgot_password(body: ForgotPasswordIn, request: Request, background: BackgroundTasks, db: Session = Depends(get_db)):
    """
    Email a one-time reset link to an approved team member. The answer is the
    same, and as quick, whether or not the email belongs to anyone: the email
    goes out after the response.
    """
    public_form_limiter.check(f"forgot:{client_ip(request)}")
    staff = db.scalar(select(models.Staff).where(models.Staff.email == body.email.lower()))
    if staff is not None and staff.status == "active":
        token, token_hash, expires = oauth2.new_setup_token(hours=settings.RESET_LINK_TTL_HOURS)
        staff.setup_token_hash = token_hash
        staff.setup_token_expires_at = expires
        db.commit()
        url = f"{settings.PUBLIC_SITE_URL.rstrip('/')}/setup-password?token={token}&reset=1"
        background.add_task(mailer.send_password_reset, staff.email, staff.name, url, settings.RESET_LINK_TTL_HOURS)
    return {"status": "If that email belongs to an approved team member, a reset link is on its way."}


@router.post("/auth/setup-password", response_model=SetupPasswordOut)
def setup_password(body: SetupPasswordIn, request: Request, db: Session = Depends(get_db)):
    """
    Set a password from a one-time link: an invite from a super admin, or a
    forgot-password email. It doesn't sign the person in: they sign in with the
    new password next. Any other session for the account is ended, and the
    person joins this edition's team.
    """
    public_form_limiter.check(f"setup:{client_ip(request)}")
    staff = db.scalar(select(models.Staff).where(models.Staff.setup_token_hash == oauth2.hash_setup_token(body.token)))
    now = datetime.now(timezone.utc)
    if staff is None or staff.setup_token_expires_at is None or staff.setup_token_expires_at < now:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="This link is invalid or has expired. Ask a super admin for a new one.")
    if staff.status != "active":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This account isn't active yet.")

    staff.password = utils.hash(body.password)
    staff.join_edition(settings.CURRENT_EDITION)  # setting up or resetting a password puts you on this year's team
    staff.setup_token_hash = None
    staff.setup_token_expires_at = None
    staff.token_version += 1
    db.commit()
    return SetupPasswordOut(status="Password saved. Sign in with your new password.", email=staff.email)

