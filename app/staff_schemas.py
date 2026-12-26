"""Request/response shapes for sign-in, staff and editions. Field names match the portal's types."""
from datetime import date, datetime
from typing import Annotated, Literal, Optional

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, StringConstraints

from .utils.auth import Role

StaffStatus = Literal["pending", "active", "deactivated"]
# One area they can help with: from the form's list, or in their own words
Specialty = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


class StaffOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    email: str  # not EmailStr: stored addresses (incl. legacy ones) must never break a response
    phone_number: Optional[str] = None
    gender: Optional[str] = None
    role: Role
    status: StaffStatus
    state: Optional[str] = None
    country: Optional[str] = None
    date_of_birth: Optional[str] = None  # stored as text; only older records have it
    address: Optional[str] = None
    denomination: Optional[str] = None
    years_of_experience: int = 0
    has_certification: bool = False
    specialties: list[str] = []
    editions: list[int] = Field(default_factory=list, validation_alias="edition_years")
    will_attend: bool = True
    nationality: Optional[str] = None
    attending_briefing: Optional[bool] = None  # null: never asked
    avatar_url: Optional[str] = Field(default=None, validation_alias="profile_image_url")
    has_password: bool = False
    created_at: datetime
    last_active_at: Optional[datetime] = None

    @classmethod
    def of(cls, staff) -> "StaffOut":
        out = cls.model_validate(staff)
        out.has_password = bool(staff.password)
        return out


class LoginResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_at: datetime
    user: StaffOut


def _password_rules(v: str) -> str:
    if len(v) < 8:
        raise ValueError("Use at least 8 characters")
    if len(v.encode()) > 72:  # bcrypt ignores anything past 72 bytes
        raise ValueError("Use at most 72 characters")
    return v


class SignupIn(BaseModel):
    """One form for joining the counselling team: profile, experience and a password."""

    name: str = Field(min_length=2, max_length=120)
    email: EmailStr
    phone_number: Optional[str] = Field(default=None, max_length=30)
    password: str
    gender: Optional[Literal["Male", "Female"]] = None
    state: Optional[str] = Field(default=None, max_length=60)
    country: Optional[str] = Field(default="Nigeria", max_length=60)
    denomination: Optional[str] = Field(default=None, max_length=100)
    years_of_experience: int = Field(default=0, ge=0, le=80)
    has_certification: bool = False
    specialties: list[Specialty] = Field(default_factory=list, max_length=20)
    will_attend: bool = True
    nationality: Optional[str] = Field(default=None, max_length=60)
    attending_briefing: Optional[bool] = None  # only asked until the briefing is over

    @field_validator("password")
    @classmethod
    def _check_password(cls, v: str) -> str:
        return _password_rules(v)


class ForgotPasswordIn(BaseModel):
    email: EmailStr


class ChangePasswordIn(BaseModel):
    current_password: str
    new_password: str

    @field_validator("new_password")
    @classmethod
    def _check_password(cls, v: str) -> str:
        return _password_rules(v)


class SignupOut(BaseModel):
    """
    What the public join form gets back. Deliberately small: nothing stored on an
    existing account is echoed to whoever typed its email.
    returning: the email already had an approved account; details were updated
    and the person is on this edition's team (sign in with the existing password).
    """
    status: Literal["pending", "returning"]
    first_name: str


class SetupPasswordOut(BaseModel):
    """Password saved. No session: the person signs in with the new password next."""
    status: str
    email: str


class SetupPasswordIn(BaseModel):
    token: str = Field(min_length=20, max_length=200)
    password: str

    @field_validator("password")
    @classmethod
    def _check_password(cls, v: str) -> str:
        return _password_rules(v)


class StaffUpdateIn(BaseModel):
    """What a super admin may change on someone's account."""

    role: Optional[Role] = None
    status: Optional[StaffStatus] = None
    name: Optional[str] = Field(default=None, min_length=2, max_length=120)
    phone_number: Optional[str] = Field(default=None, max_length=30)
    specialties: Optional[list[Specialty]] = Field(default=None, max_length=20)
    editions: Optional[list[int]] = None


class InviteIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    email: EmailStr
    role: Role = Role.USER


class SetupLinkOut(BaseModel):
    url: str
    expires_at: datetime


class InviteOut(BaseModel):
    staff: StaffOut
    setup_link: SetupLinkOut


class EditionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    year: int
    number: int
    theme: str
    starts_on: date
    ends_on: date
    venue: Optional[str] = None
    flyer_url: Optional[str] = None
    is_current: bool
