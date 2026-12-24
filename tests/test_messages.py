"""Messages from the portal: who gets them, personalisation, who may send, and the history."""
import uuid

import pytest

from app import models
from app.services import messaging, termii


@pytest.fixture
def town():
    return f"Testland-{uuid.uuid4().hex[:6]}"


@pytest.fixture
def people(db, town):
    """Five converts and a counsellee in one made-up state, so other tests' data doesn't count."""
    rows = [
        models.Convert(edition=2026, name="ADA OBI", phone_number="08031111111", email="ada@ymrtest.org", state=town, follow_up_status="new", source="web-form"),
        models.Convert(edition=2026, name="Bayo Ade", phone_number="08032222222", state=town, follow_up_status="contacted", source="web-form"),
        models.Convert(edition=2026, name="Chidi Eze", phone_number=None, email="chidi@ymrtest.org", state=town, follow_up_status="new", source="web-form"),
        models.Convert(edition=2026, name="Dupe Ola", phone_number="0803 111 1111", state=town, follow_up_status="new", source="web-form"),  # same phone as Ada
        models.Convert(edition=2026, name="Efe No", phone_number="08035555555", state=town, follow_up_status="new", source="web-form", availability_for_follow_up=False),
        models.Counsellee(edition=2026, name="Funmi Lade", phone_number="08036666666", state=town, reference=f"T-{uuid.uuid4().hex[:8]}", topics=["Grief & loss"], urgency="high", source="web-form"),
    ]
    db.add_all(rows)
    db.commit()
    yield rows
    db.query(models.MessageBatch).delete()
    db.query(models.ActivityLog).filter(models.ActivityLog.kind == "notify").delete()
    for r in rows:
        db.delete(r)
    db.commit()


@pytest.fixture
def termii_ok(monkeypatch):
    sent = []
    monkeypatch.setattr(messaging, "channel_ready", lambda c: True)
    monkeypatch.setattr(termii, "sms", lambda to, text, what: (sent.append(("sms", to, text)) or "m1", None) if not to.endswith("2222222") else (None, "DND number"))
    monkeypatch.setattr(termii, "template_email", lambda to, subject, tid, variables, what: (sent.append(("email", to, subject, variables)) or "e1", None))
    return sent


def preview(client, h, town, channel="sms", **filters):
    groups = [{"kind": "converts", "filters": {"state": [town], **filters}}]
    r = client.post("/api/messages/preview", json={"channel": channel, "audience": {"edition": 2026, "groups": groups}}, headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def test_preview_counts_filters_duplicates_and_opt_outs(client, make_staff, login, people, town):
    boss, pw = make_staff("super-admin")
    h = login(boss.email, pw)

    everyone = preview(client, h, town)
    # 4 converts who allow follow-up; Chidi has no phone; Dupe shares Ada's number; Efe opted out
    assert (everyone["people"], everyone["recipients"], everyone["no_address"], everyone["duplicates"], everyone["opted_out"]) == (4, 2, 1, 1, 1)

    new_only = preview(client, h, town, follow_up_status=["new"])
    assert new_only["people"] == 3 and new_only["label"] == f"Converts · Not yet contacted · {town}"
    by_email = preview(client, h, town, channel="email")
    assert by_email["recipients"] == 2  # Ada and Chidi

    both = client.post("/api/messages/preview", json={"channel": "sms", "audience": {"edition": 2026, "groups": [
        {"kind": "converts", "filters": {"state": [town], "follow_up_status": ["contacted"]}},
        {"kind": "counsellees", "filters": {"state": [town], "urgency": ["high"]}},
    ], "people": [{"kind": "convert", "id": people[0].id}]}}, headers=h).json()
    assert both["recipients"] == 3 and both["by_kind"] == {"convert": 2, "counsellee": 1}
    assert "1 person picked" in both["label"]


def test_send_personalises_and_records_each_result(client, make_staff, login, people, town, termii_ok, db):
    boss, pw = make_staff("super-admin")
    h = login(boss.email, pw)
    r = client.post("/api/messages", json={"channel": "sms", "message": "Hi {name}, see you at the stand!", "audience": {"edition": 2026, "groups": [{"kind": "converts", "filters": {"state": [town]}}]}}, headers=h)
    assert r.status_code == 202, r.text
    batch = client.get(f"/api/messages/{r.json()['id']}", headers=h).json()
    assert batch["status"] == "partial" and (batch["sent"], batch["failed"]) == (1, 1)
    assert ("sms", "2348031111111", "Hi Ada, see you at the stand!") in termii_ok
    failed = [x for x in batch["recipients"] if x["status"] == "failed"]
    assert failed[0]["name"] == "Bayo Ade" and failed[0]["error"] == "DND number"

    line = db.query(models.ActivityLog).filter(models.ActivityLog.kind == "notify").one()
    assert line.action == "sent an SMS to" and line.target.startswith("2 people")

    again = client.post(f"/api/messages/{batch['id']}/retry", headers=h)
    assert again.status_code == 202
    assert client.get(f"/api/messages/{batch['id']}", headers=h).json()["failed"] == 1  # still a DND number


def test_email_fills_the_one_template(client, make_staff, login, people, town, termii_ok):
    boss, pw = make_staff("super-admin")
    h = login(boss.email, pw)
    r = client.post("/api/messages", json={"channel": "email", "subject": "See you on day 2, {name}", "message": "Line one.\n\n\n\nLine two.", "audience": {"edition": 2026, "groups": [{"kind": "converts", "filters": {"state": [town], "follow_up_status": ["new"]}}]}}, headers=h)
    assert r.status_code == 202, r.text
    ada = next(x for x in termii_ok if x[1] == "ada@ymrtest.org")
    assert ada[2] == "See you on day 2, Ada"
    v = ada[3]
    assert v["first_name"] == "Ada" and v["message"] == "Line one.\n\nLine two." and v["heading"] == "See you on day 2, Ada"
    assert "new-believer" in v["reason"] and v["contact_email"]


def test_only_super_admins_send_and_admins_see_history(client, make_staff, login, people, town):
    admin, apw = make_staff("admin")
    counsellor, cpw = make_staff("user")
    a, c = login(admin.email, apw), login(counsellor.email, cpw)
    body = {"channel": "sms", "message": "hi", "audience": {"groups": [{"kind": "team"}]}}
    assert client.post("/api/messages", json=body, headers=a).status_code == 403
    assert client.post("/api/messages/preview", json={"channel": "sms", "audience": body["audience"]}, headers=a).status_code == 403
    assert client.get("/api/messages", headers=a).status_code == 200
    assert client.get("/api/messages", headers=c).status_code == 403


def test_not_set_up_and_bad_input(client, make_staff, login, people, town, monkeypatch):
    boss, pw = make_staff("super-admin")
    h = login(boss.email, pw)
    monkeypatch.setattr(messaging, "channel_ready", lambda c: c == "sms")
    aud = {"edition": 2026, "groups": [{"kind": "converts", "filters": {"state": [town]}}]}
    r = client.post("/api/messages", json={"channel": "email", "subject": "x", "message": "y", "audience": aud}, headers=h)
    assert r.status_code == 503 and "TERMII_TEMPLATE_MESSAGE" in r.json()["detail"]
    assert client.post("/api/messages", json={"channel": "email", "message": "no subject", "audience": aud}, headers=h).status_code == 422
    assert client.post("/api/messages", json={"channel": "sms", "message": "x" * 919, "audience": aud}, headers=h).status_code == 422
    nobody = {"edition": 2026, "groups": [{"kind": "converts", "filters": {"state": ["Nowhere-at-all"]}}]}
    assert client.post("/api/messages", json={"channel": "sms", "message": "hi", "audience": nobody}, headers=h).status_code == 422


def test_options_list_values_with_counts(client, make_staff, login, people, town):
    boss, pw = make_staff("super-admin")
    opts = client.get("/api/messages/options?edition=2026", headers=login(boss.email, pw)).json()
    states = next(f for f in opts["groups"]["converts"]["fields"] if f["key"] == "state")["values"]
    assert {"value": town, "label": town, "count": 4} in states  # Efe opted out, so isn't counted
    topics = next(f for f in opts["groups"]["counsellees"]["fields"] if f["key"] == "topics")["values"]
    assert any(t["value"] == "Grief & loss" for t in topics)
    assert set(opts["channels"]) == {"sms", "email"}


def test_typed_in_numbers_and_emails(client, make_staff, login, people, town, termii_ok, db):
    boss, pw = make_staff("super-admin")
    h = login(boss.email, pw)
    typed = ["Tolu Bello 0809 777 1234\n+234 809 777 5678, someone@ymrtest.org", "Ada again 08031111111", "not a number", "12"]
    audience = {"edition": 2026, "groups": [{"kind": "converts", "filters": {"state": [town]}}], "typed": typed}

    sms = client.post("/api/messages/preview", json={"channel": "sms", "audience": audience}, headers=h).json()
    # The group's 2 + Tolu + the bare number; Ada's number merges with Ada; the email can't get an SMS
    assert (sms["recipients"], sms["typed"], sms["typed_other_channel"], sms["typed_invalid_count"]) == (4, 4, 1, 2)
    assert sms["typed_invalid"] == ["not a number", "12"]
    assert sms["by_kind"] == {"convert": 2, "other": 2}
    assert sms["label"].endswith("+ 4 typed in")

    only = client.post("/api/messages", json={"channel": "sms", "message": "Hi {name}, see you!", "audience": {"edition": 2026, "typed": typed[:1]}}, headers=h)
    assert only.status_code == 202, only.text
    texts = {to: text for kind, to, text in termii_ok}
    assert texts == {"2348097771234": "Hi Tolu, see you!", "2348097775678": "Hi there, see you!"}
    rows = db.query(models.MessageRecipient).filter(models.MessageRecipient.batch_id == only.json()["id"]).all()
    assert {(r.kind, r.person_id, r.name) for r in rows} == {("other", None, "Tolu Bello"), ("other", None, None)}

    email = client.post("/api/messages/preview", json={"channel": "email", "audience": {"edition": 2026, "typed": typed}}, headers=h).json()
    assert (email["recipients"], email["typed_other_channel"], email["no_address"]) == (1, 3, 0)


def test_no_send_to_myself(client, make_staff, login):
    boss, pw = make_staff("super-admin")
    r = client.post("/api/messages/test", json={"channel": "sms", "message": "hi"}, headers=login(boss.email, pw))
    assert r.status_code in (404, 405)
