"""Super-admin capture switch, card-reader model choice, and the Claude card reader (Claude stubbed)."""
import json
from types import SimpleNamespace

import pytest

from app import models
from app.config import settings

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


@pytest.fixture(autouse=True)
def fresh_settings(db):
    db.query(models.AppSetting).delete()
    db.commit()
    yield
    db.query(models.AppSetting).delete()
    db.query(models.ActivityLog).filter_by(target="AI data capture").delete()
    for row in db.query(models.Convert).filter_by(name="Typed In"):
        db.delete(row)
    db.commit()


@pytest.fixture()
def fake_claude(monkeypatch):
    """Replace the Anthropic client; returns the list of create() calls and a way to set the reply."""
    calls: list[dict] = []
    reply = {"stop_reason": "end_turn", "card": {}}

    class Messages:
        async def create(self, **kw):
            calls.append(kw)
            body = {
                "name": "ADA OBI", "gender": "female", "email": "Ada.Obi @Mail.com", "phone_number": "08031234567",
                "date_of_birth": "", "relationship_status": "Single", "country": "Nigeria", "state": "Lagos",
                "address": "", "nearest_bus_stop": "Ojota", "age_group": "18-24", "school": "UNILAG", "occupation": "",
                "denomination": "RCCG", "is_student": True, "availability_for_follow_up": True, "unclear_fields": ["nearest_bus_stop"],
                **reply["card"],
            }
            return SimpleNamespace(
                stop_reason=reply["stop_reason"],
                content=[SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text=json.dumps(body))],
            )

    class FakeClient:
        def __init__(self, **_):
            self.messages = Messages()

    monkeypatch.setattr("app.services.ai_extraction.anthropic.AsyncAnthropic", FakeClient)
    monkeypatch.setattr("app.services.ai_extraction._client", None)  # the shared client is built on first use
    monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setattr(settings, "AI_MODEL_PROVIDER", "anthropic")
    return SimpleNamespace(calls=calls, reply=reply)


def _upload(client, headers):
    return client.post("/api/capture/extract", files=[("files", ("card.png", PNG, "image/png"))], headers=headers)


def test_defaults_capture_on_with_opus(client, make_staff, login):
    user, pw = make_staff("user")
    r = client.get("/api/settings", headers=login(user.email, pw))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["capture_enabled"] is True
    assert body["capture_model"] == "claude-opus-5-6"
    assert [m["id"] for m in body["capture_models"]] == ["claude-opus-5-6", "claude-sonnet-5-6", "claude-haiku-5-5"]


@pytest.mark.parametrize("role", ["user", "admin"])
def test_only_super_admins_change_settings(client, make_staff, login, role):
    staff, pw = make_staff(role)
    r = client.patch("/api/settings", json={"capture_enabled": False}, headers=login(staff.email, pw))
    assert r.status_code == 403


def test_super_admin_turns_capture_off_and_it_is_enforced(client, db, make_staff, login, fake_claude):
    boss, bpw = make_staff("super-admin")
    user, upw = make_staff("user")
    boss_h, user_h = login(boss.email, bpw), login(user.email, upw)

    r = client.patch("/api/settings", json={"capture_enabled": False}, headers=boss_h)
    assert r.status_code == 200 and r.json()["capture_enabled"] is False
    assert db.query(models.ActivityLog).filter_by(action="turned off", target="AI data capture").count() == 1

    r = _upload(client, user_h)
    assert r.status_code == 403 and "turned off" in r.json()["detail"]
    assert fake_claude.calls == []  # nothing was sent to Claude
    assert client.post("/api/converts", json={"name": "Typed In"}, headers=user_h).status_code == 403
    assert client.post("/api/converts/batch", json=[{"name": "Typed In"}], headers=user_h).status_code == 403
    assert client.post("/api/counsellees", json={"name": "Typed In"}, headers=boss_h).status_code == 403
    assert _upload(client, boss_h).status_code == 403  # off is off for everyone, super admins included

    assert client.patch("/api/settings", json={"capture_enabled": True}, headers=boss_h).status_code == 200
    assert client.post("/api/converts", json={"name": "Typed In"}, headers=user_h).status_code == 201
    assert _upload(client, user_h).status_code == 200


def test_card_reader_uses_the_chosen_model_and_cleans_the_reply(client, make_staff, login, fake_claude):
    boss, bpw = make_staff("super-admin")
    user, upw = make_staff("user")
    assert client.patch("/api/settings", json={"capture_model": "claude-haiku-5-5"}, headers=login(boss.email, bpw)).status_code == 200

    r = _upload(client, login(user.email, upw))
    assert r.status_code == 200, r.text
    (card,) = r.json()
    call = fake_claude.calls[0]
    assert call["model"] == "claude-haiku-5-5"
    assert call["output_config"]["format"]["type"] == "json_schema"
    assert "temperature" not in call  # current models reject sampling parameters
    assert card["name"] == "ADA OBI" and card["gender"] == "Female" and card["email"] == "ada.obi@mail.com"
    assert card["address"] is None and card["online"] is False and card["is_student"] is True
    assert card["confidence"]["nearest_bus_stop"] < 0.8 <= card["confidence"]["name"]


def test_unknown_model_is_refused(client, make_staff, login):
    boss, pw = make_staff("super-admin")
    r = client.patch("/api/settings", json={"capture_model": "gpt-4o"}, headers=login(boss.email, pw))
    assert r.status_code == 422


def test_a_refused_card_reports_an_error(client, make_staff, login, fake_claude):
    user, pw = make_staff("user")
    fake_claude.reply["stop_reason"] = "refusal"
    r = _upload(client, login(user.email, pw))
    assert r.status_code == 422 and "declined" in r.json()["detail"]
