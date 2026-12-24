"""
Termii client: template emails and SMS.

Termii authenticates with `api_key` in the JSON body, and each account has its
own base URL (TERMII_BASE_URL, shown on the Termii dashboard). Nothing here
logs the API key, a message body, or a link.
"""
import logging
import re
from typing import Optional

import httpx

from ..config import settings

logger = logging.getLogger("ymr.termii")

TIMEOUT = httpx.Timeout(15.0, connect=5.0)


def email_configured(template_id: str) -> bool:
    return bool(settings.TERMII_API_KEY and settings.TERMII_EMAIL_CONFIG_ID and template_id)


def sms_configured() -> bool:
    return bool(settings.TERMII_API_KEY and settings.TERMII_SENDER_ID)


def post(path: str, payload: dict, what: str) -> tuple[Optional[str], Optional[str]]:
    """POST to Termii. Returns (message id, None) on success, (None, reason) on any failure."""
    url = settings.TERMII_BASE_URL.rstrip("/") + path
    try:
        r = httpx.post(url, json={**payload, "api_key": settings.TERMII_API_KEY}, timeout=TIMEOUT)
    except httpx.HTTPError as e:
        logger.error("Termii %s: request failed (%s)", what, type(e).__name__)
        return None, "Couldn't reach Termii"
    try:
        data = r.json()
    except ValueError:
        data = {}
    if r.status_code < 300 and str(data.get("code", "")).lower() == "ok":
        message_id = str(data.get("message_id") or data.get("message_id_str") or "")
        logger.info("Termii %s: sent (message_id=%s)", what, message_id or "?")
        return message_id or "ok", None
    reason = str(data.get("message") or data.get("error") or "")[:200]
    logger.error("Termii %s: rejected (HTTP %s) %s", what, r.status_code, reason)
    return None, reason or f"Termii refused it (HTTP {r.status_code})"


def _post(path: str, payload: dict, what: str) -> Optional[str]:
    """POST to Termii. Returns the message id on success, None on any failure."""
    return post(path, payload, what)[0]


def send_template_email(to_email: str, subject: str, template_id: str, variables: dict[str, str], what: str) -> Optional[str]:
    return template_email(to_email, subject, template_id, variables, what)[0]


def template_email(to_email: str, subject: str, template_id: str, variables: dict[str, str], what: str) -> tuple[Optional[str], Optional[str]]:
    """Send one template email. Returns (message id, None) or (None, reason)."""
    return post(
        "/api/templates/send-email",
        {
            "email": to_email,
            "subject": subject,
            "email_configuration_id": settings.TERMII_EMAIL_CONFIG_ID,
            "template_id": template_id,
            "variables": variables,
        },
        what,
    )


_NON_DIGITS = re.compile(r"\D")


def normalize_phone(raw: Optional[str]) -> Optional[str]:
    """
    Termii wants international format without '+': 2348031234567.
    Accepts 08031234567, 8031234567, +234 803 123 4567, 234-803-..., and
    other countries' numbers written with a + or 00 prefix.
    """
    if not raw:
        return None
    s = raw.strip()
    international = s.startswith("+") or s.startswith("00")
    d = _NON_DIGITS.sub("", s)
    if s.startswith("00"):
        d = d[2:]
    if d.startswith("234") and len(d) == 13:
        return d
    if not international:
        if len(d) == 11 and d.startswith("0") and d[1] in "789":
            return "234" + d[1:]
        if len(d) == 10 and d[0] in "789":
            return "234" + d
        return None
    return d if 8 <= len(d) <= 15 else None


def sms(phone: str, text: str, what: str) -> tuple[Optional[str], Optional[str]]:
    """Send one SMS. Returns (message id, None) or (None, reason)."""
    to = normalize_phone(phone)
    if to is None:
        logger.warning("Termii %s: not a usable phone number", what)
        return None, "Not a usable phone number"
    return post(
        "/api/sms/send",
        {
            "to": to,
            "from": settings.TERMII_SENDER_ID,
            "sms": text,
            "type": "plain",
            "channel": settings.TERMII_SMS_CHANNEL,
        },
        what,
    )


def send_sms(phone: str, text: str, what: str) -> Optional[str]:
    return sms(phone, text, what)[0]


def balance() -> Optional[dict]:
    """The Termii account balance, e.g. {"balance": 1520.5, "currency": "NGN"}; None if it can't be read."""
    if not settings.TERMII_API_KEY:
        return None
    try:
        r = httpx.get(settings.TERMII_BASE_URL.rstrip("/") + "/api/get-balance", params={"api_key": settings.TERMII_API_KEY}, timeout=TIMEOUT)
        data = r.json()
    except (httpx.HTTPError, ValueError):
        return None
    if r.status_code >= 300 or "balance" not in data:
        return None
    try:
        return {"balance": float(data["balance"]), "currency": str(data.get("currency") or "NGN")}
    except (TypeError, ValueError):
        return None
