"""Termii email + SMS: payloads, failure handling, the email fallback and the test endpoint."""
import logging

import httpx
import pytest

from app.config import settings
from app.services import mailer, termii


class FakeResponse:
    def __init__(self, status_code: int, body):
        self.status_code = status_code
        self._body = body

    def json(self):
        if isinstance(self._body, Exception):
            raise self._body
        return self._body


@pytest.fixture()
def termii_on(monkeypatch):
    """Termii configured, with every outgoing call captured instead of sent."""
    for key, value in {
        "TERMII_BASE_URL": "https://termii.example/",
        "TERMII_API_KEY": "tk-secret-value",
        "TERMII_SENDER_ID": "YMRFollowUp",
        "TERMII_SMS_CHANNEL": "generic",
        "TERMII_EMAIL_CONFIG_ID": "cfg-1",
        "TERMII_TEMPLATE_PASSWORD_RESET": "tpl-reset",
        "TERMII_TEMPLATE_APPROVAL": "tpl-approval",
    }.items():
        monkeypatch.setattr(settings, key, value)
    calls = []
    reply = {"response": FakeResponse(200, {"code": "ok", "message_id": "m-123", "message": "Successfully Sent"})}

    def fake_post(url, json=None, timeout=None):
        calls.append((url, json))
        r = reply["response"]
        if isinstance(r, Exception):
            raise r
        return r

    monkeypatch.setattr(termii.httpx, "post", fake_post)
    return calls, reply


# ---- phone numbers -------------------------------------------------------------


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("08031234567", "2348031234567"),
        ("0803 123 4567", "2348031234567"),
        ("8031234567", "2348031234567"),
        ("+234 803 123 4567", "2348031234567"),
        ("234-803-123-4567", "2348031234567"),
        ("09061234567", "2349061234567"),
        ("+44 7700 900123", "447700900123"),
        ("0044 7700 900123", "447700900123"),
        ("12345", None),
        ("0603123456", None),
        ("", None),
        (None, None),
    ],
)
def test_normalize_phone(raw, expected):
    assert termii.normalize_phone(raw) == expected


# ---- requests ------------------------------------------------------------------


def test_sms_payload(termii_on):
    calls, _ = termii_on
    assert termii.send_sms("0803 123 4567", "Hello", "test") == "m-123"
    url, body = calls[0]
    assert url == "https://termii.example/api/sms/send"
    assert body == {
        "api_key": "tk-secret-value",
        "to": "2348031234567",
        "from": "YMRFollowUp",
        "sms": "Hello",
        "type": "plain",
        "channel": "generic",
    }


def test_sms_to_a_bad_number_is_not_sent(termii_on):
    calls, _ = termii_on
    assert termii.send_sms("123", "Hello", "test") is None
    assert calls == []


def test_password_reset_email_payload(termii_on, caplog):
    calls, _ = termii_on
    link = "https://www.ymrcounselling.com/setup-password?token=SECRET-TOKEN&reset=1"
    with caplog.at_level(logging.INFO):
        assert mailer.send_password_reset("grace@ymrtest.org", "Grace Okafor", link, 2) is True
    url, body = calls[0]
    assert url == "https://termii.example/api/templates/send-email"
    assert body["email"] == "grace@ymrtest.org" and body["email_configuration_id"] == "cfg-1"
    assert body["template_id"] == "tpl-reset" and body["api_key"] == "tk-secret-value"
    assert body["variables"] == {"first_name": "Grace", "link": link, "hours": "2"}
    assert "SECRET-TOKEN" not in caplog.text and "tk-secret-value" not in caplog.text


def test_approval_email_uses_its_own_template(termii_on):
    calls, _ = termii_on
    assert mailer.send_approval("ade@ymrtest.org", "Ade", "https://www.ymrcounselling.com/login") is True
    assert calls[0][1]["template_id"] == "tpl-approval"
    assert calls[0][1]["variables"] == {"first_name": "Ade", "link": "https://www.ymrcounselling.com/login"}


@pytest.mark.parametrize(
    "response",
    [
        FakeResponse(200, {"code": "error", "message": "Invalid Sender Id"}),
        FakeResponse(401, {"message": "Unauthorized"}),
        FakeResponse(500, ValueError("not json")),
        httpx.ConnectTimeout("slow"),
    ],
)
def test_termii_failures_return_false_and_log_no_secrets(termii_on, caplog, response):
    calls, reply = termii_on
    reply["response"] = response
    with caplog.at_level(logging.INFO):
        assert mailer.send_password_reset("g@ymrtest.org", "G", "https://x/setup-password?token=SECRET-TOKEN", 2) is False
    assert "SECRET-TOKEN" not in caplog.text and "tk-secret-value" not in caplog.text


def test_unconfigured_email_sends_nothing(monkeypatch):
    monkeypatch.setattr(settings, "TERMII_API_KEY", "")
    sent = []
    monkeypatch.setattr(termii.httpx, "post", lambda *a, **k: sent.append(a))
    assert mailer.send_approval("a@ymrtest.org", "A", "https://x/login") is False
    assert sent == []


# ---- test endpoint ---------------------------------------------------------------


@pytest.fixture()
def fresh_test_limiter():
    from app.routers.notify import test_limiter

    test_limiter.reset()


def test_only_super_admins_can_send_tests(client, make_staff, login, termii_on, fresh_test_limiter):
    calls, _ = termii_on
    for role in ("user", "admin"):
        staff, pw = make_staff(role)
        r = client.post("/api/notifications/test", json={"channel": "sms", "to": "08031234567"}, headers=login(staff.email, pw))
        assert r.status_code == 403
    assert calls == []
    assert client.post("/api/notifications/test", json={"channel": "sms", "to": "08031234567"}).status_code == 401


def test_super_admin_test_sms_and_email(client, db, make_staff, login, termii_on, fresh_test_limiter):
    from app import models

    calls, _ = termii_on
    boss, pw = make_staff("super-admin")
    h = login(boss.email, pw)
    r = client.post("/api/notifications/test", json={"channel": "sms", "to": "0803 123 4567"}, headers=h)
    assert r.status_code == 200 and r.json() == {"status": "sent", "message_id": "m-123"}
    r = client.post("/api/notifications/test", json={"channel": "email", "to": "boss@ymrtest.org"}, headers=h)
    assert r.status_code == 200
    assert [c[0].rsplit("/", 2)[-2:] for c in calls] == [["sms", "send"], ["templates", "send-email"]]
    targets = [a.target for a in db.query(models.ActivityLog).filter_by(staff_id=boss.id, kind="notify")]
    assert sorted(targets) == ["bo…@ymrtest.org", "…4567"]


def test_test_endpoint_errors(client, make_staff, login, termii_on, monkeypatch, fresh_test_limiter):
    _, reply = termii_on
    boss, pw = make_staff("super-admin")
    h = login(boss.email, pw)
    assert client.post("/api/notifications/test", json={"channel": "sms", "to": "12345"}, headers=h).status_code == 422
    assert client.post("/api/notifications/test", json={"channel": "email", "to": "not-an-email"}, headers=h).status_code == 422
    reply["response"] = FakeResponse(200, {"code": "error", "message": "Insufficient balance"})
    assert client.post("/api/notifications/test", json={"channel": "sms", "to": "08031234567"}, headers=h).status_code == 502
    monkeypatch.setattr(settings, "TERMII_API_KEY", "")
    r = client.post("/api/notifications/test", json={"channel": "email", "to": "boss@ymrtest.org"}, headers=h)
    assert r.status_code == 503
