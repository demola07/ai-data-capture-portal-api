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
from ..staff_schemas import ChangePasswordIn, ForgotPasswordIn, LoginResponse, SetupPasswordIn, SetupPasswordOut, SignupIn, StaffOut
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


@router.post("/auth/signup", status_code=status.HTTP_201_CREATED, response_model=StaffOut)
def signup(body: SignupIn, request: Request, db: Session = Depends(get_db)):
    """
    Join the counselling team. The account starts as a pending counsellor (`user`);
    the person signs in with this password once a super admin approves them.
    """
    public_form_limiter.check(f"signup:{client_ip(request)}")
    email = body.email.lower()
    staff = db.scalar(select(models.Staff).where(models.Staff.email == email))

    if staff is not None:
        # Someone who applied through the public "join the team" form can claim their application here
        if staff.status == "pending" and not staff.password:
            staff.password = utils.hash(body.password)
            for key, value in body.model_dump(exclude={"email", "password"}, exclude_unset=True).items():
                setattr(staff, key, value)
            db.commit()
            db.refresh(staff)
            return StaffOut.of(staff)
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="An account with this email already exists.")

    staff = models.Staff(
        **body.model_dump(exclude={"email", "password", "name"}),
        name=body.name.strip(),
        email=email,
        password=utils.hash(body.password),
        role=utils.Role.USER,  # never taken from the request
        status="pending",
    )
    staff.editions = [models.StaffEdition(edition=settings.CURRENT_EDITION)]
    db.add(staff)
    db.commit()
    db.refresh(staff)
    return StaffOut.of(staff)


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
    new password next. Any other session for the account is ended.
    """
    public_form_limiter.check(f"setup:{client_ip(request)}")
    staff = db.scalar(select(models.Staff).where(models.Staff.setup_token_hash == oauth2.hash_setup_token(body.token)))
    now = datetime.now(timezone.utc)
    if staff is None or staff.setup_token_expires_at is None or staff.setup_token_expires_at < now:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="This link is invalid or has expired. Ask a super admin for a new one.")
    if staff.status != "active":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This account isn't active yet.")

    staff.password = utils.hash(body.password)
    staff.setup_token_hash = None
    staff.setup_token_expires_at = None
    staff.token_version += 1
    db.commit()
    return SetupPasswordOut(status="Password saved. Sign in with your new password.", email=staff.email)

