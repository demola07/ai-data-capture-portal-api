"""Converts, counsellees, public forms, analytics and exports."""
import re

import pytest

from app import models

COUNSEL = {
    "name": "Adaeze Okafor",
    "phone_number": "08031234567",
    "counselling_reason": "I want to grow in prayer and be consistent.",
    "consent": True,
}


@pytest.fixture()
def as_role(make_staff, login):
    def _as(role: str):
        staff, pw = make_staff(role)
        return staff, login(staff.email, pw)

    return _as


# ---- roles ------------------------------------------------------------------


def test_counsellor_role_reads_converts_and_captures_but_cannot_edit(client, as_role):
    _, h = as_role("user")
    assert client.get("/api/converts?edition=2025", headers=h).status_code == 200
    created = client.post("/api/converts", json={"name": "Captured Person", "source": "form-upload"}, headers=h)
    assert created.status_code == 201 and created.json()["edition"] == 2026
    cid = created.json()["id"]
    assert client.patch("/api/converts", json={"ids": [cid], "patch": {"follow_up_status": "contacted"}}, headers=h).status_code == 403
    assert client.get("/api/counsellees", headers=h).json() == []  # only those assigned to them
    assert client.post("/api/converts/delete", json={"ids": [cid]}, headers=h).status_code == 403
    assert client.post(f"/api/converts/{cid}/notes", json={"type": "call", "text": "hi"}, headers=h).status_code == 403


def test_editions_filter_lists(client, as_role):
    _, h = as_role("admin")
    names = {c["name"] for c in client.get("/api/converts?edition=2025", headers=h).json()}
    assert {"New Army altar night", "New Army follow-up"} <= names
    assert "Floodgates altar night" not in names
    assert client.get("/api/converts?edition=1999", headers=h).status_code == 422


# ---- follow-up and timeline -------------------------------------------------------


def test_status_and_assignment_changes_are_recorded(client, as_role, make_staff):
    admin, h = as_role("admin")
    counsellor, _ = make_staff("user")
    cid = client.post("/api/converts", json={"name": "Follow Me"}, headers=h).json()["id"]

    r = client.patch("/api/converts", json={"ids": [cid], "patch": {"follow_up_status": "contacted", "assigned_to": counsellor.id}, "note": "Prayed together"}, headers=h)
    assert r.status_code == 200, r.text
    row = r.json()[0]
    assert row["follow_up_status"] == "contacted" and row["assigned_to"] == counsellor.id and row["last_contacted_at"]
    kinds = [(n["type"], n["text"]) for n in row["notes"]]
    assert ("status", "Status changed to contacted") in kinds
    assert ("assignment", f"Assigned to {counsellor.name}") in kinds
    assert ("note", "Prayed together") in kinds
    assert all(n["by"] for n in row["notes"]) and all("at" in n for n in row["notes"])


def test_cannot_assign_to_an_inactive_person(client, as_role, make_staff):
    _, h = as_role("admin")
    pending, _ = make_staff("user", status="pending")
    cid = client.post("/api/converts", json={"name": "X Person"}, headers=h).json()["id"]
    assert client.patch("/api/converts", json={"ids": [cid], "patch": {"assigned_to": pending.id}}, headers=h).status_code == 422


def test_assigning_a_counsellee_moves_it_to_assigned(client, as_role, make_staff):
    _, h = as_role("admin")
    counsellor, _ = make_staff("user")
    ref = client.post("/api/public/counselling-requests", json=COUNSEL).json()["reference"]
    row = next(c for c in client.get("/api/counsellees", headers=h).json() if c["reference"] == ref)
    out = client.patch("/api/counsellees", json={"ids": [row["id"]], "patch": {"assigned_to": counsellor.id}}, headers=h).json()[0]
    assert out["status"] == "assigned"


def test_bulk_delete_needs_records_delete(client, as_role):
    _, admin = as_role("admin")
    ids = [client.post("/api/converts", json={"name": f"Bulk {i}"}, headers=admin).json()["id"] for i in range(3)]
    assert client.post("/api/converts/delete", json={"ids": ids}, headers=admin).status_code == 204
    assert client.get(f"/api/converts/{ids[0]}", headers=admin).status_code == 404


# ---- public website forms -----------------------------------------------------------


def test_counselling_request_is_triaged_and_gets_a_reference(client, as_role):
    r = client.post("/api/public/counselling-requests", json={**COUNSEL, "counselling_reason": "I've been feeling anxious and overwhelmed, sometimes I want to end it."})
    assert r.status_code == 201, r.text
    body = r.json()
    assert re.fullmatch(r"26CT-[2-9A-HJ-NP-Z]{4}", body["reference"]) and body["first_name"] == "Adaeze"
    _, h = as_role("admin")
    row = next(c for c in client.get("/api/counsellees", headers=h).json() if c["reference"] == body["reference"])
    assert row["urgency"] == "high" and "Mental & emotional health" in row["topics"] and row["status"] == "pending"
    assert row["source"] == "web-form" and row["notes"][0]["by"] == "Website"


def test_counselling_needs_no_consent_box(client, as_role):
    """The form now says details are kept confidential; submitting is agreement."""
    body = {k: v for k, v in COUNSEL.items() if k != "consent"}
    r = client.post("/api/public/counselling-requests", json={**body, "topics": ["Finances"], "topic_other": "Visa and travel worries"})
    assert r.status_code == 201, r.text
    _, h = as_role("admin")
    row = next(c for c in client.get("/api/counsellees", headers=h).json() if c["reference"] == r.json()["reference"])
    assert row["topics"][:1] == ["Finances"] and "Other" in row["topics"] and row["topic_other"] == "Visa and travel worries"


def test_counsellor_sees_and_updates_only_their_counsellees(client, as_role, make_staff, login):
    _, admin = as_role("admin")
    me, pw = make_staff("user")
    h = login(me.email, pw)
    other, _ = make_staff("user")
    mine = client.post("/api/public/counselling-requests", json=COUNSEL).json()["reference"]
    theirs = client.post("/api/public/counselling-requests", json={**COUNSEL, "name": "Someone Else"}).json()["reference"]
    rows = {c["reference"]: c["id"] for c in client.get("/api/counsellees", headers=admin).json()}
    client.patch("/api/counsellees", json={"ids": [rows[mine]], "patch": {"assigned_to": me.id}}, headers=admin)
    client.patch("/api/counsellees", json={"ids": [rows[theirs]], "patch": {"assigned_to": other.id}}, headers=admin)

    listed = client.get("/api/counsellees", headers=h).json()
    assert [c["reference"] for c in listed] == [mine]
    assert client.get(f"/api/counsellees/{rows[theirs]}", headers=h).status_code == 404

    # Update their details, status and the session report
    r = client.patch(
        "/api/counsellees",
        json={"ids": [rows[mine]], "patch": {"status": "follow-up", "state": "Ogun", "session_report": "  Met after the evening service. Prayed; next call Friday.  "}},
        headers=h,
    )
    assert r.status_code == 200, r.text
    row = r.json()[0]
    assert row["status"] == "follow-up" and row["state"] == "Ogun"
    assert row["session_report"] == "Met after the evening service. Prayed; next call Friday."
    assert row["report_by"] == me.name and row["report_updated_at"]
    assert "Session report written" in [n["text"] for n in row["notes"]]

    # Can't hand them on, touch someone else's, or delete
    assert client.patch("/api/counsellees", json={"ids": [rows[mine]], "patch": {"assigned_to": other.id}}, headers=h).status_code == 403
    assert client.patch("/api/counsellees", json={"ids": [rows[theirs]], "patch": {"status": "resolved"}}, headers=h).status_code == 404
    assert client.post("/api/counsellees/delete", json={"ids": [rows[mine]]}, headers=h).status_code == 403
    # Can log a call on their own, not on someone else's
    assert client.post(f"/api/counsellees/{rows[mine]}/notes", json={"type": "call", "text": "Called, no answer"}, headers=h).status_code == 201
    assert client.post(f"/api/counsellees/{rows[theirs]}/notes", json={"type": "call", "text": "x"}, headers=h).status_code == 404


def test_new_believer_form_does_not_echo_the_record(client, as_role):
    r = client.post("/api/public/new-believers", json={"name": "Tobi Adeyemi", "phone_number": "08031112222", "online": True})
    assert r.status_code == 202 and r.json() == {"status": "received", "first_name": "Tobi"}
    _, h = as_role("user")
    row = next(c for c in client.get("/api/converts", headers=h).json() if c["name"] == "Tobi Adeyemi")
    assert row["source"] == "web-form" and row["online"] is True and row["follow_up_status"] == "new"


def test_public_forms_are_rate_limited(client):
    codes = [client.post("/api/public/new-believers", json={"name": f"Spam {i}", "phone_number": "08030000000"}).status_code for i in range(21)]
    assert codes[:20] == [202] * 20 and codes[20] == 429


def test_public_forms_reject_bad_input(client):
    assert client.post("/api/public/new-believers", json={"name": "A", "phone_number": "1"}).status_code == 422
    assert client.post("/api/public/new-believers", json={"name": "Okay Name", "phone_number": "08031112222", "email": "not-an-email"}).status_code == 422


# ---- analytics, activity, exports ---------------------------------------------------


def test_summary_hides_counsellee_figures_from_counsellors(client, as_role):
    client.post("/api/public/counselling-requests", json=COUNSEL)
    _, user = as_role("user")
    _, admin = as_role("admin")
    u = client.get("/api/analytics/summary?edition=2026", headers=user).json()
    a = client.get("/api/analytics/summary?edition=2026", headers=admin).json()
    assert u["counsellees"] == 0 and u["topics"] == [] and a["counsellees"] >= 1
    assert a["converts"] == u["converts"] and [f["label"] for f in a["funnel"]] == ["Captured", "Contacted", "Connected to church", "Discipled"]


def test_compare_needs_analytics_and_returns_each_year(client, as_role):
    _, user = as_role("user")
    _, admin = as_role("admin")
    assert client.get("/api/analytics/compare?editions=2024,2025", headers=user).status_code == 403
    years = [s["edition"] for s in client.get("/api/analytics/compare?editions=2025,2024,2026", headers=admin).json()]
    assert years == [2024, 2025, 2026]


def test_activity_and_export_log(client, as_role):
    _, user = as_role("user")
    _, admin = as_role("admin")
    assert client.post("/api/exports", json={"dataset": "converts", "editions": [2025], "format": "xlsx", "rows": 12}, headers=user).status_code == 403
    assert client.post("/api/exports", json={"dataset": "converts", "editions": [2025], "format": "xlsx", "rows": 12}, headers=admin).status_code == 201
    assert client.get("/api/exports", headers=admin).json()[0]["rows"] == 12
    actions = [a["action"] for a in client.get("/api/activity", headers=admin).json()]
    assert "exported" in actions


def test_public_stats_are_aggregates_only(client):
    body = client.get("/api/public/stats").json()
    assert set(body) == {"convertsFollowedUp", "counselled", "counsellors"}


def test_staff_directory_is_names_only(client, as_role):
    _, user = as_role("user")
    entry = client.get("/api/staff-directory", headers=user).json()[0]
    assert set(entry) == {"id", "name", "editions", "specialties"}


def test_migrated_counsellees_have_references_and_status(db):
    rows = db.query(models.Counsellee).filter(models.Counsellee.name.in_(["Floodgates counsellee", "New Army counsellee"])).all()
    refs = {r.name: r.reference for r in rows}
    assert refs["Floodgates counsellee"].startswith("24FG-") and refs["New Army counsellee"].startswith("25NA-")


# ---- cards with a badly written email -------------------------------------------------


@pytest.mark.parametrize("email", ["ada@gmail", "ada.gmail.com", "ada@gmail,com", "ada @ gmail", "x" * 300])
def test_a_bad_email_never_stops_cards_from_saving(client, as_role, email):
    _, h = as_role("user")
    cards = [{"name": "Good Email", "email": " Good@Mail.com "}, {"name": "Bad Email", "phone_number": "08030000000", "email": email, "source": "form-upload"}]
    r = client.post("/api/converts/batch", json=cards, headers=h)
    assert r.status_code == 201, r.text
    good, bad = r.json()
    assert good["email"].lower() == "good@mail.com" and not any("Email to check" in n["text"] for n in good["notes"])
    assert bad["email"] is None and bad["phone_number"] == "08030000000"
    (text,) = [n["text"] for n in bad["notes"] if "Email to check" in n["text"]]
    assert email[:200] in text  # what was written is kept for someone to check


@pytest.mark.parametrize("email", ["", "  ", "nil", "N/A", "None", "-", None])
def test_no_email_is_saved_as_blank_without_a_note(client, as_role, email):
    _, h = as_role("user")
    r = client.post("/api/converts", json={"name": "No Email", "email": email}, headers=h)
    assert r.status_code == 201, r.text
    assert r.json()["email"] is None and [n["type"] for n in r.json()["notes"]] == ["created"]


def test_the_note_on_a_bad_email_cannot_be_set_from_outside(client, as_role):
    _, h = as_role("user")
    r = client.post("/api/converts", json={"name": "Sneaky", "unusable_email": "x", "_unusable_email": "x"}, headers=h)
    assert r.status_code == 201 and len(r.json()["notes"]) == 1


def test_other_mistakes_are_still_refused(client, as_role):
    _, h = as_role("user")
    assert client.post("/api/converts/batch", json=[{"name": "X", "gender": "Robot", "email": "bad"}], headers=h).status_code == 422
