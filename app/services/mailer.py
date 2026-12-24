"""
Transactional email (sign-ups, approvals, password resets), sent with Termii templates.

The templates live in the Termii dashboard (copies in ops/email-templates/);
the API fills in their variables. Until Termii is configured nothing is sent:
in development the message is logged so you can click the link; in
production only a warning is logged, never the link.
"""
import logging

from ..config import settings
from . import termii

logger = logging.getLogger("ymr.mailer")


def _first_name(name: str) -> str:
    return (name or "").split()[0] if (name or "").split() else "there"


def _send(to_email: str, subject: str, template_id: str, variables: dict[str, str], what: str) -> bool:
    if not termii.email_configured(template_id):
        if settings.is_production:
            logger.warning("Email not configured for '%s'; not sent", what)
        else:
            logger.info("DEV EMAIL to %s\nSubject: %s\n%s", to_email, subject, variables)
        return False
    return termii.send_template_email(to_email, subject, template_id, variables, what) is not None


def send_password_reset(to_email: str, name: str, url: str, hours: int) -> bool:
    return _send(
        to_email,
        "Reset your YMR Counselling password",
        settings.TERMII_TEMPLATE_PASSWORD_RESET,
        {"first_name": _first_name(name), "link": url, "hours": str(hours)},
        "password reset email",
    )


def send_approval(to_email: str, name: str, login_url: str) -> bool:
    return _send(
        to_email,
        "You're approved — welcome to the YMR counselling team",
        settings.TERMII_TEMPLATE_APPROVAL,
        {"first_name": _first_name(name), "link": login_url},
        "approval email",
    )


def send_application_received(to_email: str, name: str) -> bool:
    return _send(
        to_email,
        "We've received your application to serve at YMR",
        settings.TERMII_TEMPLATE_APPLICATION_RECEIVED,
        {"first_name": _first_name(name)},
        "application received email",
    )


def send_welcome_back(to_email: str, name: str, login_url: str) -> bool:
    return _send(
        to_email,
        "Welcome back to the YMR counselling team",
        settings.TERMII_TEMPLATE_WELCOME_BACK,
        {"first_name": _first_name(name), "link": login_url},
        "welcome back email",
    )
