"""Request/response shapes for converts, counsellees and their timelines. Names match the portal's types."""
from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, EmailStr, Field, PrivateAttr, field_validator, model_validator, validate_email

FollowUpStatus = Literal["new", "contacted", "connected", "discipled", "unreachable"]
CounselleeStatus = Literal["pending", "assigned", "in-session", "follow-up", "resolved"]
Urgency = Literal["low", "medium", "high"]
Source = Literal["form-upload", "web-form", "manual", "import"]
TimelineType = Literal["note", "call", "sms", "email", "whatsapp", "status", "assignment", "created"]
PreferredMode = Literal["In person at YMR", "Phone call", "WhatsApp"]

_short = dict(default=None, max_length=200)


class TimelineOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    created_at: datetime = Field(serialization_alias="at")
    author: str = Field(serialization_alias="by")
    type: str
    text: str


class PersonFields(BaseModel):
    """Fields both converts and counsellees carry. All optional: paper forms are often incomplete."""

    name: Optional[str] = Field(**_short)
    gender: Optional[Literal["Male", "Female"]] = None
    email: Optional[EmailStr] = None
    phone_number: Optional[str] = Field(default=None, max_length=40)
    date_of_birth: Optional[str] = Field(default=None, max_length=20)
    age_group: Optional[str] = Field(default=None, max_length=20)
    relationship_status: Optional[str] = Field(default=None, max_length=20)
    country: Optional[str] = Field(default=None, max_length=60)
    state: Optional[str] = Field(default=None, max_length=60)
    address: Optional[str] = Field(default=None, max_length=300)
    nearest_bus_stop: Optional[str] = Field(default=None, max_length=120)
    is_student: Optional[bool] = False
    school: Optional[str] = Field(default=None, max_length=200)
    occupation: Optional[str] = Field(default=None, max_length=120)
    denomination: Optional[str] = Field(default=None, max_length=100)

    @field_validator("email", mode="before")
    @classmethod
    def _blank_email(cls, v):
        return v or None


class PersonOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    edition: int
    name: Optional[str] = None
    gender: Optional[str] = None
    email: Optional[str] = None  # stored values, not re-validated
    phone_number: Optional[str] = None
    date_of_birth: Optional[str] = None
    age_group: Optional[str] = None
    relationship_status: Optional[str] = None
    country: Optional[str] = None
    state: Optional[str] = None
    address: Optional[str] = None
    nearest_bus_stop: Optional[str] = None
    is_student: Optional[bool] = False
    school: Optional[str] = None
    occupation: Optional[str] = None
    denomination: Optional[str] = None
    source: str
    created_at: datetime
    assigned_to: Optional[int] = None
    notes: list[TimelineOut] = []


class ConvertOut(PersonOut):
    kind: Literal["convert"] = "convert"
    online: Optional[bool] = False
    availability_for_follow_up: bool = True
    follow_up_status: str
    last_contacted_at: Optional[datetime] = None


class CounselleeOut(PersonOut):
    kind: Literal["counsellee"] = "counsellee"
    reference: str
    counselling_reason: Optional[str] = None
    topics: list[str] = []
    topic_other: Optional[str] = None
    urgency: str
    preferred_mode: Optional[str] = None
    status: str
    session_at: Optional[datetime] = None
    counsellor_comments: Optional[str] = None
    counsellor_name: Optional[str] = None
    session_report: Optional[str] = None
    report_updated_at: Optional[datetime] = None
    report_by: Optional[str] = None


# ---- writes ---------------------------------------------------------------


# What people write in the email box when they don't have one
_NO_EMAIL = {"nil", "none", "null", "no", "na", "n/a", "n.a", "n.a.", "nill", "-", "--", "."}


class ConvertIn(PersonFields):
    """A convert's card. A badly written email never stops the card (or the others sent
    with it) from being saved: it's left blank and kept as `unusable_email` for a note."""

    edition: Optional[int] = None  # defaults to the current edition
    online: bool = False
    availability_for_follow_up: bool = True
    source: Source = "manual"
    _unusable_email: Optional[str] = PrivateAttr(default=None)

    @property
    def unusable_email(self) -> Optional[str]:
        return self._unusable_email

    @model_validator(mode="wrap")
    @classmethod
    def _keep_the_card(cls, data, handler):
        unusable = None
        if isinstance(data, dict) and isinstance(data.get("email"), str):
            email = data["email"].strip()
            try:
                validate_email(email)
            except ValueError:
                data = {**data, "email": None}
                unusable = email[:200] if email.lower() not in {"", *_NO_EMAIL} else None
        card = handler(data)
        card._unusable_email = unusable
        return card


class CounselleeIn(PersonFields):
    edition: Optional[int] = None
    counselling_reason: str = Field(default="", max_length=5000)
    topics: list[str] = Field(default_factory=list, max_length=12)
    topic_other: Optional[str] = Field(default=None, max_length=200)
    preferred_mode: Optional[PreferredMode] = None
    source: Source = "manual"


class ConvertPatch(PersonFields):
    follow_up_status: Optional[FollowUpStatus] = None
    assigned_to: Optional[int] = None
    online: Optional[bool] = None
    availability_for_follow_up: Optional[bool] = None


class CounselleePatch(PersonFields):
    status: Optional[CounselleeStatus] = None
    assigned_to: Optional[int] = None
    urgency: Optional[Urgency] = None
    topics: Optional[list[str]] = Field(default=None, max_length=12)
    topic_other: Optional[str] = Field(default=None, max_length=200)
    counselling_reason: Optional[str] = Field(default=None, max_length=5000)
    session_at: Optional[datetime] = None
    counsellor_comments: Optional[str] = Field(default=None, max_length=3000)
    session_report: Optional[str] = Field(default=None, max_length=20000)
    preferred_mode: Optional[PreferredMode] = None


class BulkConvertPatch(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=2000)
    patch: ConvertPatch
    note: Optional[str] = Field(default=None, max_length=2000)


class BulkCounselleePatch(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=2000)
    patch: CounselleePatch
    note: Optional[str] = Field(default=None, max_length=2000)


class IdsIn(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=2000)


class NoteIn(BaseModel):
    type: TimelineType = "note"
    text: str = Field(min_length=1, max_length=2000)


# ---- public website forms --------------------------------------------------------


class PublicNewBelieverIn(PersonFields):
    name: str = Field(min_length=2, max_length=200)
    phone_number: str = Field(min_length=7, max_length=40)
    online: bool = False
    availability_for_follow_up: bool = True


class PublicCounsellingIn(PersonFields):
    name: str = Field(min_length=2, max_length=200)
    phone_number: str = Field(min_length=7, max_length=40)
    counselling_reason: str = Field(min_length=3, max_length=5000)
    topics: list[str] = Field(default_factory=list, max_length=12)
    topic_other: Optional[str] = Field(default=None, max_length=200)
    preferred_mode: PreferredMode = "In person at YMR"
    # The form now says details are kept confidential; submitting is agreement.
    # Still accepted so older copies of the page keep working.
    consent: bool = True


class PublicCounsellingOut(BaseModel):
    reference: str
    first_name: str
    phone_number: str
    preferred_mode: str


class StaffDirectoryEntry(BaseModel):
    """Who's who, for showing assigned counsellors. Names only, so every role may read it."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    editions: list[int] = Field(default_factory=list, validation_alias="edition_years")
    specialties: list[str] = []
