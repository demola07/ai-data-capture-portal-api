from sqlalchemy import ARRAY, Column, Date, Integer, String, Boolean, ForeignKey, TIMESTAMP, text, Text, Enum as SQLAlchemyEnum
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import relationship
from .database import Base
from . import utils
from .config import settings

ROLE_ENUM = SQLAlchemyEnum(utils.Role, name="role", values_callable=lambda x: [e.value for e in x], create_type=False)


class Edition(Base):
    """One YMR year. Every convert and counsellee belongs to an edition."""
    __tablename__ = "editions"

    year = Column(Integer, primary_key=True, autoincrement=False)
    number = Column(Integer, nullable=False, unique=True)
    theme = Column(String, nullable=False)
    starts_on = Column(Date, nullable=False)
    ends_on = Column(Date, nullable=False)
    venue = Column(String, nullable=True)
    flyer_url = Column(String, nullable=True)
    is_current = Column(Boolean, nullable=False, server_default="false")
    created_at = Column(TIMESTAMP(timezone=True), nullable=False, server_default=text("now()"))


class Staff(Base):
    """Everyone who can sign in to the portal. Replaces the separate users and counsellors logins."""
    __tablename__ = "staff"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String, nullable=False)
    email = Column(String, nullable=False, unique=True)  # always stored lower-case
    password = Column(String, nullable=True)  # bcrypt hash; null until set
    phone_number = Column(String, nullable=True)
    gender = Column(String, nullable=True)
    role = Column(ROLE_ENUM, nullable=False, server_default="user")
    status = Column(String, nullable=False, server_default="pending")  # pending | active | deactivated
    country = Column(String, nullable=True)
    state = Column(String, nullable=True)
    date_of_birth = Column(String, nullable=True)
    address = Column(String, nullable=True)
    denomination = Column(String, nullable=True)
    years_of_experience = Column(Integer, nullable=False, server_default="0")
    has_certification = Column(Boolean, nullable=False, server_default="false")
    specialties = Column(ARRAY(String), nullable=False, server_default="{}")
    will_attend = Column(Boolean, nullable=False, server_default="true")
    is_available_for_training = Column(Boolean, nullable=False, server_default="true")
    nationality = Column(String, nullable=True)
    attending_briefing = Column(Boolean, nullable=True)  # null: never asked
    profile_image_url = Column(String, nullable=True)
    certificates = Column(String, nullable=True)  # JSON array of S3 URLs
    setup_token_hash = Column(String, nullable=True)
    setup_token_expires_at = Column(TIMESTAMP(timezone=True), nullable=True)
    token_version = Column(Integer, nullable=False, server_default="0")  # bump to sign out everywhere
    last_active_at = Column(TIMESTAMP(timezone=True), nullable=True)
    legacy_user_id = Column(Integer, nullable=True)
    legacy_counsellor_id = Column(Integer, nullable=True)
    created_at = Column(TIMESTAMP(timezone=True), nullable=False, server_default=text("now()"))

    editions = relationship("StaffEdition", cascade="all, delete-orphan", lazy="selectin")

    @property
    def edition_years(self) -> list[int]:
        return sorted(e.edition for e in self.editions)

    def join_edition(self, year: int) -> None:
        """Put this person on that edition's team (no-op if they're already on it)."""
        if year not in self.edition_years:
            self.editions.append(StaffEdition(edition=year))


class StaffEdition(Base):
    __tablename__ = "staff_editions"

    staff_id = Column(Integer, ForeignKey("staff.id", ondelete="CASCADE"), primary_key=True)
    edition = Column(Integer, ForeignKey("editions.year"), primary_key=True)


class Convert(Base):
    __tablename__ = "converts"

    id = Column(Integer, primary_key=True, nullable=False, autoincrement=True)
    edition = Column(Integer, ForeignKey("editions.year"), nullable=False, index=True, default=lambda: settings.CURRENT_EDITION)
    name = Column(String, nullable=True)
    gender = Column(String, nullable=True)
    email = Column(String, nullable=True)
    phone_number = Column(String, nullable=True)
    date_of_birth = Column(String, nullable=True)
    relationship_status = Column(String, nullable=True)
    country = Column(String, nullable=True)
    state = Column(String, nullable=True)
    address = Column(String, nullable=True)
    nearest_bus_stop = Column(String, nullable=True)
    is_student = Column(Boolean, server_default='FALSE', nullable=True)
    age_group = Column(String, nullable=True)
    school = Column(String, nullable=True)
    occupation = Column(String, nullable=True)
    denomination = Column(String, nullable=True)
    availability_for_follow_up = Column(Boolean, server_default='TRUE', nullable=False)
    online=Column(Boolean, server_default='FALSE', nullable=True)
    # follow-up (2026)
    follow_up_status = Column(String, nullable=False, server_default="new")  # new | contacted | connected | discipled | unreachable
    assigned_to = Column(Integer, ForeignKey("staff.id", ondelete="SET NULL"), nullable=True, index=True)
    last_contacted_at = Column(TIMESTAMP(timezone=True), nullable=True)
    source = Column(String, nullable=False, server_default="import")  # form-upload | web-form | manual | import
    form_image_url = Column(String, nullable=True)
    created_at = Column(TIMESTAMP(timezone=True),
                        nullable=False, server_default=text('now()'))

    notes = relationship("TimelineEntry", primaryjoin="Convert.id == TimelineEntry.convert_id", order_by="TimelineEntry.created_at",
                         cascade="all, delete-orphan", lazy="selectin")


class Counsellee(Base):
    __tablename__ = "counsellee"

    id = Column(Integer, primary_key=True, nullable=False, autoincrement=True)
    edition = Column(Integer, ForeignKey("editions.year"), nullable=False, index=True, default=lambda: settings.CURRENT_EDITION)
    name = Column(String, nullable=True)
    gender = Column(String, nullable=True)
    email = Column(String, nullable=True)  # not unique: the same person may come back another year
    phone_number = Column(String, nullable=True)
    date_of_birth = Column(String, nullable=True)
    relationship_status = Column(String, nullable=True)
    country = Column(String, nullable=True)
    state = Column(String, nullable=True)
    address = Column(String, nullable=True)
    nearest_bus_stop = Column(String, nullable=True)
    is_student = Column(Boolean, server_default='FALSE', nullable=True)
    age_group = Column(String, nullable=True)
    school = Column(String, nullable=True)
    occupation = Column(String, nullable=True)
    denomination = Column(String, nullable=True)
    counselling_reason= Column(String, nullable=True)
    counsellor_name= Column(String, nullable=True)
    counsellor_comments= Column(String, nullable=True)
    attended_to= Column(Boolean, server_default='FALSE', nullable=True)  # legacy; see status
    # triage and case management (2026)
    reference = Column(String, nullable=False, unique=True)
    topics = Column(ARRAY(String), nullable=False, server_default="{}")
    topic_other = Column(String, nullable=True)  # their own words when no listed topic fits
    urgency = Column(String, nullable=False, server_default="low")  # low | medium | high
    preferred_mode = Column(String, nullable=True)  # In person at YMR | Phone call | WhatsApp
    status = Column(String, nullable=False, server_default="pending")  # pending | assigned | in-session | follow-up | resolved
    assigned_to = Column(Integer, ForeignKey("staff.id", ondelete="SET NULL"), nullable=True, index=True)
    session_at = Column(TIMESTAMP(timezone=True), nullable=True)
    # The assigned counsellor's write-up after meeting them
    session_report = Column(Text, nullable=True)
    report_updated_at = Column(TIMESTAMP(timezone=True), nullable=True)
    report_by = Column(String, nullable=True)
    source = Column(String, nullable=False, server_default="import")
    created_at = Column(TIMESTAMP(timezone=True),
                        nullable=False, server_default=text('now()'))

    notes = relationship("TimelineEntry", primaryjoin="Counsellee.id == TimelineEntry.counsellee_id", order_by="TimelineEntry.created_at",
                         cascade="all, delete-orphan", lazy="selectin")


class TimelineEntry(Base):
    """Contact history for one convert or counsellee: calls, notes, status changes."""
    __tablename__ = "timeline_entries"

    id = Column(Integer, primary_key=True, autoincrement=True)
    convert_id = Column(Integer, ForeignKey("converts.id", ondelete="CASCADE"), nullable=True, index=True)
    counsellee_id = Column(Integer, ForeignKey("counsellee.id", ondelete="CASCADE"), nullable=True, index=True)
    staff_id = Column(Integer, ForeignKey("staff.id", ondelete="SET NULL"), nullable=True)
    author = Column(String, nullable=False)  # kept even if the staff member is removed
    type = Column(String, nullable=False)  # note | call | sms | email | whatsapp | status | assignment | created
    # created_at must come before `text`: the column name shadows sqlalchemy.text in the class body
    created_at = Column(TIMESTAMP(timezone=True), nullable=False, server_default=text("now()"))
    text = Column(Text, nullable=False)


class ActivityLog(Base):
    """Audit trail shown on the portal's activity page."""
    __tablename__ = "activity_log"

    id = Column(Integer, primary_key=True, autoincrement=True)
    edition = Column(Integer, ForeignKey("editions.year"), nullable=True)
    staff_id = Column(Integer, ForeignKey("staff.id", ondelete="SET NULL"), nullable=True)
    actor = Column(String, nullable=False)
    kind = Column(String, nullable=False)  # capture | edit | notify | export | access | create | delete
    action = Column(String, nullable=False)
    target = Column(String, nullable=False)
    created_at = Column(TIMESTAMP(timezone=True), nullable=False, server_default=text("now()"), index=True)


class ExportLog(Base):
    __tablename__ = "export_log"

    id = Column(Integer, primary_key=True, autoincrement=True)
    staff_id = Column(Integer, ForeignKey("staff.id", ondelete="SET NULL"), nullable=True)
    actor = Column(String, nullable=False)
    dataset = Column(String, nullable=False)
    editions = Column(ARRAY(Integer), nullable=False, server_default="{}")
    format = Column(String, nullable=False)
    row_count = Column(Integer, nullable=False)
    created_at = Column(TIMESTAMP(timezone=True), nullable=False, server_default=text("now()"))


class Counsellor(Base):
    """Legacy (2024-2025). Kept read-only until staff is verified in production; see Staff."""
    __tablename__ = "counsellors"

    id = Column(Integer, primary_key=True, nullable=False, autoincrement=True)
    name = Column(String, nullable=False)  # Full Name
    email = Column(String, nullable=False, unique=True)  # Email
    password = Column(String, nullable=True)  # Hashed password for authentication
    phone_number = Column(String, nullable=True) # Phone Number
    gender = Column(String, nullable=True)     # Gender Enum
    country = Column(String, nullable=True)
    state = Column(String, nullable=True)
    date_of_birth = Column(String, nullable=True)
    address = Column(String, nullable=True)          # Address
    years_of_experience = Column(Integer, nullable=True) # Years of Experience
    has_certification = Column(Boolean, nullable=False, default=False)  # Professional Certification
    denomination = Column(String(100), nullable=True)  # Denomination
    will_attend_ymr = Column(Boolean, nullable=False, default=True)  # Attendance at Event
    is_available_for_training = Column(Boolean, nullable=False, default=True)  # Availability
    profile_image_url = Column(String, nullable=True)  # S3 URL for profile image
    certificates = Column(String, nullable=True)  # JSON array of certificate S3 URLs
    is_active = Column(Boolean, nullable=False, server_default='FALSE')  # Account activation status
    role = Column(SQLAlchemyEnum(utils.Role, values_callable=lambda x: [e.value for e in x]), nullable=False, server_default='user')  # Access level (user, admin, super-admin)
    created_at = Column(TIMESTAMP(timezone=True), nullable=False, server_default=text("now()"))  # Timestamp



class User(Base):
    """Legacy (2024-2025). Kept read-only until staff is verified in production; see Staff."""
    __tablename__ = "users"
    id = Column(Integer, primary_key=True, nullable=False)
    email = Column(String, nullable=False, unique=True)
    password = Column(String, nullable=False)
    created_at = Column(TIMESTAMP(timezone=True),
                        nullable=False, server_default=text('now()'))
    role = Column(SQLAlchemyEnum(utils.Role, values_callable=lambda x: [e.value for e in x]), nullable=False)


class NotificationLog(Base):
    """Tracks notification sends - optimized for bulk operations"""
    __tablename__ = "notification_logs"
    
    id = Column(Integer, primary_key=True, nullable=False, autoincrement=True)
    batch_id = Column(String, unique=True, nullable=False, index=True)
    
    # Notification details
    type = Column(String, nullable=False)  # sms, whatsapp, email
    channel = Column(String, nullable=True)  # dnd, generic, whatsapp, voice (for Termii)
    subject = Column(String, nullable=True)  # For email or message title
    message = Column(String, nullable=False)
    
    # Recipient information
    total_recipients = Column(Integer, nullable=False)
    recipient_sample = Column(String, nullable=True)  # Store first 3 recipients as JSON array for reference
    
    # Status tracking
    status = Column(String, nullable=False)  # sent, failed, partial, pending
    successful_count = Column(Integer, server_default='0', nullable=False)
    failed_count = Column(Integer, server_default='0', nullable=False)
    
    # Provider details
    provider = Column(String, nullable=False)  # termii, twilio, sendgrid, etc.
    provider_message_id = Column(String, nullable=True)
    provider_response = Column(String, nullable=True)  # Store full provider response as JSON
    
    # Cost and metadata
    total_cost = Column(String, server_default='0', nullable=False)
    error_message = Column(String, nullable=True)
    meta = Column(String, nullable=True)  # Additional data as JSON (e.g., media URLs for WhatsApp)
    
    # User tracking
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_by_email = Column(String, nullable=True)  # Store email for reference
    
    # Timestamps
    created_at = Column(TIMESTAMP(timezone=True), nullable=False, server_default=text('now()'))
    sent_at = Column(TIMESTAMP(timezone=True), nullable=True)
    completed_at = Column(TIMESTAMP(timezone=True), nullable=True)


class NotificationTemplate(Base):
    __tablename__ = "notification_templates"
    
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, unique=True, index=True, nullable=False)
    type = Column(String, nullable=False)  # email, sms, whatsapp
    subject = Column(String, nullable=True)  # For email only
    body = Column(Text, nullable=False)
    html_body = Column(Text, nullable=True)  # For email only
    header_image = Column(String, nullable=True)  # Optional header image URL
    description = Column(String, nullable=True)
    variables = Column(String, nullable=True)  # JSON string of required variables
    is_active = Column(Boolean, default=True)
    created_at = Column(TIMESTAMP(timezone=True), nullable=False, server_default=text('now()'))
    updated_at = Column(TIMESTAMP(timezone=True), nullable=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=True)
    
    creator = relationship("User")


class AppSetting(Base):
    """Portal-wide switches a super admin controls (e.g. AI data capture on/off, which Claude model reads cards)."""
    __tablename__ = "app_settings"

    key = Column(String, primary_key=True)
    value = Column(JSONB, nullable=False)
    updated_by = Column(String, nullable=True)
    updated_at = Column(TIMESTAMP(timezone=True), nullable=False, server_default=text("now()"), onupdate=text("now()"))


class CaptureUpload(Base):
    """One request to the AI card reader: who sent it, how many cards, and how many couldn't be read.

    Cards dropped together share a batch id, which keeps them on one activity-log line.
    """
    __tablename__ = "capture_uploads"

    id = Column(Integer, primary_key=True, autoincrement=True)
    edition = Column(Integer, ForeignKey("editions.year"), nullable=False, index=True)
    staff_id = Column(Integer, ForeignKey("staff.id", ondelete="SET NULL"), nullable=True)
    staff_name = Column(String, nullable=False)
    batch = Column(String(64), nullable=True, index=True)
    activity_id = Column(Integer, ForeignKey("activity_log.id", ondelete="SET NULL"), nullable=True)
    cards = Column(Integer, nullable=False)
    failed = Column(Integer, nullable=False, server_default=text("0"))
    model = Column(String, nullable=True)
    created_at = Column(TIMESTAMP(timezone=True), nullable=False, server_default=text("now()"))


class MessageBatch(Base):
    """One email or SMS a super admin sent from the portal, to a group of people."""
    __tablename__ = "message_batches"

    id = Column(Integer, primary_key=True, autoincrement=True)
    edition = Column(Integer, ForeignKey("editions.year"), nullable=False, index=True)
    channel = Column(String, nullable=False)  # sms | email
    subject = Column(String, nullable=True)  # email only
    heading = Column(String, nullable=True)  # email only
    body = Column(Text, nullable=False)
    audience = Column(JSONB, nullable=False)  # the filters, as chosen
    audience_label = Column(String, nullable=False)
    status = Column(String, nullable=False, server_default="sending")  # sending | sent | partial | failed
    total = Column(Integer, nullable=False, server_default=text("0"))
    sent = Column(Integer, nullable=False, server_default=text("0"))
    failed = Column(Integer, nullable=False, server_default=text("0"))
    created_by = Column(Integer, ForeignKey("staff.id", ondelete="SET NULL"), nullable=True)
    created_by_name = Column(String, nullable=False)
    created_at = Column(TIMESTAMP(timezone=True), nullable=False, server_default=text("now()"))
    finished_at = Column(TIMESTAMP(timezone=True), nullable=True)

    recipients = relationship("MessageRecipient", cascade="all, delete-orphan", lazy="noload", back_populates="batch")


class MessageRecipient(Base):
    __tablename__ = "message_recipients"

    id = Column(Integer, primary_key=True, autoincrement=True)
    batch_id = Column(Integer, ForeignKey("message_batches.id", ondelete="CASCADE"), nullable=False, index=True)
    kind = Column(String, nullable=False)  # convert | counsellee | staff | other (typed in)
    person_id = Column(Integer, nullable=True)  # empty for a number or email typed in
    name = Column(String, nullable=True)
    address = Column(String, nullable=False)  # phone number or email
    status = Column(String, nullable=False, server_default="pending")  # pending | sent | failed
    message_id = Column(String, nullable=True)
    error = Column(String, nullable=True)
    sent_at = Column(TIMESTAMP(timezone=True), nullable=True)

    batch = relationship("MessageBatch", back_populates="recipients")
