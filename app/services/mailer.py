"""
Transactional email (password resets, approvals) through Brevo's API.

Without BREVO_API_KEY nothing is sent: in development the message is logged so
you can click the link; in production only a warning is logged, never the link.
"""
import logging

import httpx

from ..config import settings

logger = logging.getLogger("ymr.mailer")

BREVO_URL = "https://api.brevo.com/v3/smtp/email"


def send_email(to_email: str, to_name: str, subject: str, html: str, text: str) -> bool:
    if not settings.BREVO_API_KEY:
        if settings.is_production:
            logger.warning("Email not configured (BREVO_API_KEY unset); '%s' to %s was not sent", subject, to_email)
        else:
            logger.info("DEV EMAIL to %s <%s>\nSubject: %s\n\n%s", to_name, to_email, subject, text)
        return False
    try:
        r = httpx.post(
            BREVO_URL,
            headers={"api-key": settings.BREVO_API_KEY, "accept": "application/json"},
            json={
                "sender": {"email": settings.MAIL_FROM_EMAIL, "name": settings.MAIL_FROM_NAME},
                "to": [{"email": to_email, "name": to_name}],
                "subject": subject,
                "htmlContent": html,
                "textContent": text,
            },
            timeout=10,
        )
        if r.status_code >= 300:
            logger.error("Brevo rejected '%s' to %s: %s", subject, to_email, r.status_code)
            return False
        return True
    except httpx.HTTPError as e:
        logger.error("Brevo request failed for '%s': %s", subject, e)
        return False


def _layout(heading: str, body_html: str, button_text: str, url: str) -> str:
    return f"""<!doctype html><html><body style="margin:0;background:#f6efe6;font-family:Arial,sans-serif;color:#211d1a">
<table width="100%" cellpadding="0" cellspacing="0"><tr><td align="center" style="padding:32px 16px">
<table width="560" cellpadding="0" cellspacing="0" style="max-width:560px;background:#ffffff;border-radius:16px;overflow:hidden">
<tr><td style="background:#0e0b09;padding:24px;text-align:center;color:#fbaa1a;font-size:20px;font-weight:bold;letter-spacing:4px">CITY TAKERS</td></tr>
<tr><td style="padding:28px">
<h1 style="font-size:22px;margin:0 0 16px">{heading}</h1>{body_html}
<p style="margin:28px 0"><a href="{url}" style="background:#f68b1e;color:#0e0b09;text-decoration:none;font-weight:bold;padding:12px 22px;border-radius:999px;display:inline-block">{button_text}</a></p>
<p style="font-size:12px;color:#6b625a">If the button doesn't work, copy this link into your browser:<br>{url}</p>
</td></tr></table>
<p style="font-size:12px;color:#8a8178">YMR Counselling &amp; Follow-up</p>
</td></tr></table></body></html>"""


def send_password_reset(to_email: str, name: str, url: str, hours: int) -> bool:
    body = f"<p>Hi {name.split()[0]},</p><p>Someone asked to reset the password for your YMR Counselling portal account. This link works once and expires in {hours} hours.</p><p>If it wasn't you, ignore this email; your password won't change.</p>"
    text = f"Hi {name.split()[0]},\n\nReset your YMR Counselling portal password (link works once, expires in {hours} hours):\n{url}\n\nIf it wasn't you, ignore this email."
    return send_email(to_email, name, "Reset your YMR Counselling password", _layout("Reset your password", body, "Choose a new password", url), text)


def send_approval(to_email: str, name: str, login_url: str) -> bool:
    body = f"<p>Hi {name.split()[0]},</p><p>Your account on the YMR Counselling portal has been approved. You can now sign in with the email and password you chose when you signed up.</p>"
    text = f"Hi {name.split()[0]},\n\nYour YMR Counselling portal account has been approved. Sign in here with the password you chose:\n{login_url}"
    return send_email(to_email, name, "You're approved — welcome to the YMR counselling team", _layout("You're in!", body, "Sign in to the portal", login_url), text)
