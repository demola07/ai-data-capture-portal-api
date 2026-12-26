"""Sign-in, roles and the three holes closed in 3.0."""
from datetime import datetime, timedelta, timezone

import pytest

from app import models, oauth2, utils


# ---- the old holes are gone ------------------------------------------------


@pytest.mark.parametrize(
    "method,path",
    [
        ("post", "/api/users/register"),  # created accounts with any role, no login
        ("post", "/api/counsellors/setup-password"),  # set anyone's first password
        ("post", "/api/notifications/sms"),  # any signed-in user could send
        ("post", "/api/notifications/email"),
        ("post", "/api/templates/"),
    ],
)
def test_removed_endpoints_are_gone(client, method, path):
    r = getattr(client, method)(path, json={"email": "x@y.z", "password": "whatever123", "role": "super-admin"})
    assert r.status_code == 404


def test_signup_cannot_choose_a_role_and_starts_pending(client, db):
    r = client.post(
        "/api/auth/signup",
        json={"name": "Eager Person", "email": "Eager@Example.com", "password": "longenough1", "role": "super-admin"},
    )
    assert r.status_code == 201, r.text
    assert r.json() == {"status": "pending", "first_name": "Eager"}
    row = db.query(models.Staff).filter_by(email="eager@example.com").one()
    assert row.role.value == "user" and row.status == "pending"

    r = client.post("/api/login", data={"username": "eager@example.com", "password": "longenough1"})
    assert r.status_code == 403 and "awaiting approval" in r.json()["detail"]


def test_login_errors_do_not_reveal_which_emails_exist(client, make_staff):
    staff, _ = make_staff("admin")
    wrong = client.post("/api/login", data={"username": staff.email, "password": "nope-nope-nope"})
    unknown = client.post("/api/login", data={"username": "nobody@ymrtest.org", "password": "nope-nope-nope"})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()


def test_pending_status_only_revealed_after_correct_password(client, make_staff):
    staff, _ = make_staff("user", status="pending")
    r = client.post("/api/login", data={"username": staff.email, "password": "wrong-password"})
    assert r.status_code == 401


def test_login_is_rate_limited(client, make_staff):
    staff, _ = make_staff("user")
    codes = [client.post("/api/login", data={"username": staff.email, "password": "bad-password"}).status_code for _ in range(11)]
    assert codes[:10] == [401] * 10 and codes[10] == 429


# ---- roles -----------------------------------------------------------------


@pytest.mark.parametrize("role,expected", [("user", 403), ("admin", 403), ("super-admin", 200)])
def test_only_super_admins_change_access(client, make_staff, login, role, expected):
    actor, pw = make_staff(role)
    target, _ = make_staff("user", status="pending")
    r = client.patch(f"/api/staff/{target.id}", json={"status": "active"}, headers=login(actor.email, pw))
    assert r.status_code == expected


def test_counsellors_cannot_list_the_team(client, make_staff, login):
    actor, pw = make_staff("user")
    assert client.get("/api/staff", headers=login(actor.email, pw)).status_code == 403


def test_admins_see_a_team_members_full_profile(client, db, make_staff, login):
    admin, pw = make_staff("admin")
    counsellor, cpw = make_staff("user")
    counsellor.date_of_birth, counsellor.address = "1990-05-04", "3 Church Street"
    db.commit()
    seen = client.get(f"/api/staff/{counsellor.id}", headers=login(admin.email, pw)).json()
    assert (seen["date_of_birth"], seen["address"]) == ("1990-05-04", "3 Church Street")
    assert "password" not in seen
    assert client.get(f"/api/staff/{admin.id}", headers=login(counsellor.email, cpw)).status_code == 403


def test_approval_lets_someone_sign_in(client, make_staff, login):
    admin, pw = make_staff("super-admin")
    pending, ppw = make_staff("user", status="pending")
    assert client.patch(f"/api/staff/{pending.id}", json={"status": "active"}, headers=login(admin.email, pw)).status_code == 200
    assert client.post("/api/login", data={"username": pending.email, "password": ppw}).status_code == 200


def test_role_change_signs_the_person_out(client, make_staff, login):
    admin, pw = make_staff("super-admin")
    target, tpw = make_staff("admin")
    old = login(target.email, tpw)
    assert client.get("/api/auth/me", headers=old).status_code == 200
    client.patch(f"/api/staff/{target.id}", json={"role": "user"}, headers=login(admin.email, pw))
    assert client.get("/api/auth/me", headers=old).status_code == 401
    assert client.get("/api/auth/me", headers=login(target.email, tpw)).json()["role"] == "user"


def test_super_admin_cannot_lock_themselves_out(client, make_staff, login):
    admin, pw = make_staff("super-admin")
    r = client.patch(f"/api/staff/{admin.id}", json={"role": "user"}, headers=login(admin.email, pw))
    assert r.status_code == 400


def test_deactivated_tokens_stop_working(client, make_staff, login):
    admin, pw = make_staff("super-admin")
    target, tpw = make_staff("user")
    old = login(target.email, tpw)
    client.patch(f"/api/staff/{target.id}", json={"status": "deactivated"}, headers=login(admin.email, pw))
    assert client.get("/api/auth/me", headers=old).status_code == 401


def test_deactivated_staff_lose_every_session_and_all_access(client, make_staff, login):
    """Every device they were signed in on stops working at once, for reads and writes, and they can't sign back in."""
    admin, pw = make_staff("super-admin")
    target, tpw = make_staff("admin")
    phone, laptop = login(target.email, tpw), login(target.email, tpw)
    assert client.get("/api/converts", headers=phone).status_code == 200

    client.patch(f"/api/staff/{target.id}", json={"status": "deactivated"}, headers=login(admin.email, pw))
    for session in (phone, laptop):
        assert client.get("/api/converts", headers=session).status_code == 401
        assert client.get("/api/counsellees", headers=session).status_code == 401
        assert client.get("/api/staff", headers=session).status_code == 401
        assert client.get("/api/settings", headers=session).status_code == 401
        assert client.post("/api/converts", json={"name": "Should not save"}, headers=session).status_code == 401
        assert client.patch("/api/converts", json={"ids": [1], "patch": {}}, headers=session).status_code == 401
    r = client.post("/api/login", data={"username": target.email, "password": tpw})
    assert r.status_code == 403 and "deactivated" in r.json()["detail"]


def test_record_routes_require_sign_in(client):
    assert client.get("/api/converts").status_code == 401
    assert client.get("/api/counsellees").status_code == 401


# ---- invites and setup links --------------------------------------------------


def test_invite_gives_a_single_use_setup_link(client, make_staff, login):
    admin, pw = make_staff("super-admin")
    r = client.post("/api/staff/invite", json={"name": "New Admin", "email": "newadmin@ymrtest.org", "role": "admin"}, headers=login(admin.email, pw))
    assert r.status_code == 201, r.text
    token = r.json()["setup_link"]["url"].split("token=")[1]

    r = client.post("/api/auth/setup-password", json={"token": token, "password": "brand-new-password"})
    assert r.status_code == 200 and r.json()["email"] == "newadmin@ymrtest.org"
    assert "access_token" not in r.json()  # no session: they sign in with the new password
    assert client.post("/api/auth/setup-password", json={"token": token, "password": "another-password"}).status_code == 400
    assert client.post("/api/login", data={"username": "newadmin@ymrtest.org", "password": "brand-new-password"}).status_code == 200


def test_expired_setup_links_are_refused(client, make_staff, db):
    staff, _ = make_staff("user", password=None)
    token, token_hash, _ = oauth2.new_setup_token()
    row = db.get(models.Staff, staff.id)
    row.setup_token_hash = token_hash
    row.setup_token_expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    db.commit()
    assert client.post("/api/auth/setup-password", json={"token": token, "password": "whatever-password"}).status_code == 400


def test_change_password_signs_out_other_devices(client, make_staff, login):
    staff, pw = make_staff("user")
    first = login(staff.email, pw)
    r = client.post("/api/auth/change-password", json={"current_password": pw, "new_password": "a-better-password"}, headers=first)
    assert r.status_code == 200
    assert client.get("/api/auth/me", headers=first).status_code == 401
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {r.json()['access_token']}"}).status_code == 200


# ---- public forms ------------------------------------------------------------


def test_signup_stores_the_whole_application(client, db):
    r = client.post(
        "/api/auth/signup",
        json={
            "name": "Grace Counsellor",
            "email": "grace@ymrtest.org",
            "password": "grace-password",
            "phone_number": "08031234567",
            "years_of_experience": 4,
            "has_certification": True,
            "specialties": ["Grief", "Marriage", " Visa worries "],
            "denomination": "RCCG",
            "nationality": "Ghana",
            "attending_briefing": False,
        },
    )
    assert r.status_code == 201, r.text
    row = db.query(models.Staff).filter_by(email="grace@ymrtest.org").one()
    assert row.status == "pending" and row.specialties == ["Grief", "Marriage", "Visa worries"] and row.years_of_experience == 4
    assert row.nationality == "Ghana" and row.attending_briefing is False
    # Applying again while waiting updates the same application, never a second account
    again = client.post("/api/auth/signup", json={"name": "Grace Updated", "email": "Grace@ymrtest.org", "password": "another-password", "phone_number": "08039999999"})
    assert again.status_code == 201 and again.json()["status"] == "pending"
    db.expire_all()
    rows = db.query(models.Staff).filter_by(email="grace@ymrtest.org").all()
    assert len(rows) == 1 and rows[0].name == "Grace Updated" and rows[0].phone_number == "08039999999" and rows[0].status == "pending"
    assert utils.verify("grace-password", rows[0].password)  # the password set first is kept
    assert rows[0].nationality == "Ghana" and rows[0].attending_briefing is False  # not sent this time, so kept


def _sent(monkeypatch):
    sent = []
    monkeypatch.setattr("app.services.mailer.send_application_received", lambda email, name: sent.append(("received", email)) or True)
    monkeypatch.setattr("app.services.mailer.send_welcome_back", lambda email, name, url: sent.append(("welcome-back", email)) or True)
    return sent


def test_new_signups_get_an_application_received_email(client, monkeypatch):
    sent = _sent(monkeypatch)
    r = client.post("/api/auth/signup", json={"name": "New Person", "email": "new.person@ymrtest.org", "password": "longenough1"})
    assert r.status_code == 201
    assert sent == [("received", "new.person@ymrtest.org")]


def test_returning_counsellor_is_updated_and_joins_this_edition_without_changing_access(client, db, make_staff, login, monkeypatch):
    sent = _sent(monkeypatch)
    old, pw = make_staff("admin")
    row = db.get(models.Staff, old.id)
    row.editions = [models.StaffEdition(edition=2025)]  # served last year only
    db.commit()

    r = client.post(
        "/api/auth/signup",
        json={"name": "Returning Admin", "email": old.email.upper(), "password": "attacker-password", "phone_number": "08030000001", "specialties": ["Youth"]},
    )
    assert r.status_code == 201 and r.json() == {"status": "returning", "first_name": "Returning"}
    db.expire_all()
    rows = db.query(models.Staff).filter_by(email=old.email).all()
    assert len(rows) == 1
    row = rows[0]
    assert row.name == "Returning Admin" and row.phone_number == "08030000001" and row.specialties == ["Youth"]
    assert row.edition_years == [2025, 2026]
    assert row.role.value == "admin" and row.status == "active"  # access unchanged
    login(old.email, pw)  # old password still works ...
    assert client.post("/api/login", data={"username": old.email, "password": "attacker-password"}).status_code == 401  # ... the typed one doesn't
    assert sent == [("welcome-back", old.email)]  # the owner hears about it


def test_returning_counsellor_without_a_password_does_not_get_one_from_the_form(client, db, make_staff, monkeypatch):
    _sent(monkeypatch)
    old, _ = make_staff("user", password=None)
    r = client.post("/api/auth/signup", json={"name": "No Password", "email": old.email, "password": "longenough1"})
    assert r.status_code == 201 and r.json()["status"] == "returning"
    db.expire_all()
    assert db.get(models.Staff, old.id).password is None  # they use "Forgot password", which goes to their inbox


def test_deactivated_accounts_stay_deactivated(client, db, make_staff, monkeypatch):
    sent = _sent(monkeypatch)
    old, _ = make_staff("user", status="deactivated")
    r = client.post("/api/auth/signup", json={"name": "Gone Person", "email": old.email, "password": "longenough1"})
    assert r.status_code == 201 and r.json()["status"] == "pending"
    db.expire_all()
    assert db.get(models.Staff, old.id).status == "deactivated" and sent == []


def test_approval_emails_the_counsellor(client, make_staff, login, monkeypatch):
    sent = []
    monkeypatch.setattr("app.services.mailer.send_approval", lambda email, name, url: sent.append((email, url)) or True)
    admin, pw = make_staff("super-admin")
    pending, _ = make_staff("user", status="pending")
    client.patch(f"/api/staff/{pending.id}", json={"status": "active"}, headers=login(admin.email, pw))
    from app.config import settings

    assert sent == [(pending.email, f"{settings.PUBLIC_SITE_URL.rstrip('/')}/login")]


# ---- forgot password -------------------------------------------------------------


def test_forgot_password_answers_the_same_for_unknown_emails(client, make_staff):
    staff, _ = make_staff("user")
    known = client.post("/api/auth/forgot-password", json={"email": staff.email})
    unknown = client.post("/api/auth/forgot-password", json={"email": "nobody-here@ymrtest.org"})
    assert known.status_code == unknown.status_code == 202 and known.json() == unknown.json()


def test_forgot_password_resets_with_the_emailed_link(client, make_staff, monkeypatch):
    links = []
    monkeypatch.setattr("app.services.mailer.send_password_reset", lambda email, name, url, hours: links.append(url) or True)
    staff, _ = make_staff("admin")
    client.post("/api/auth/forgot-password", json={"email": staff.email.upper()})
    assert len(links) == 1 and "reset=1" in links[0]
    token = links[0].split("token=")[1].split("&")[0]
    assert client.post("/api/auth/setup-password", json={"token": token, "password": "fresh-password-1"}).status_code == 200
    assert client.post("/api/login", data={"username": staff.email, "password": "fresh-password-1"}).status_code == 200


def test_no_reset_link_for_pending_accounts(client, make_staff, monkeypatch):
    links = []
    monkeypatch.setattr("app.services.mailer.send_password_reset", lambda *a: links.append(a) or True)
    staff, _ = make_staff("user", status="pending")
    client.post("/api/auth/forgot-password", json={"email": staff.email})
    assert links == []


# ---- browser access ------------------------------------------------------------


def test_cors_only_allows_listed_sites(client):
    ok = client.options("/api/editions", headers={"Origin": "http://localhost:8080", "Access-Control-Request-Method": "GET"})
    bad = client.options("/api/editions", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "GET"})
    assert ok.headers.get("access-control-allow-origin") == "http://localhost:8080"
    assert "access-control-allow-origin" not in bad.headers


def test_editions_are_public(client):
    r = client.get("/api/editions")
    assert r.status_code == 200 and r.json()[0]["year"] == 2026 and r.json()[0]["is_current"] is True


def _on_2025_only(db, staff):
    row = db.get(models.Staff, staff.id)
    row.editions = [models.StaffEdition(edition=2025)]
    db.commit()


def test_approving_someone_puts_them_on_this_years_team(client, db, make_staff, login, monkeypatch):
    monkeypatch.setattr("app.services.mailer.send_approval", lambda *a: True)
    admin, pw = make_staff("super-admin")
    pending, _ = make_staff("user", status="pending")
    _on_2025_only(db, pending)
    r = client.patch(f"/api/staff/{pending.id}", json={"status": "active"}, headers=login(admin.email, pw))
    assert r.status_code == 200, r.text
    db.expire_all()
    assert db.get(models.Staff, pending.id).edition_years == [2025, 2026]


def test_setting_or_resetting_a_password_puts_them_on_this_years_team(client, db, make_staff):
    staff, _ = make_staff("user")
    _on_2025_only(db, staff)
    token, token_hash, expires = oauth2.new_setup_token()
    row = db.get(models.Staff, staff.id)
    row.setup_token_hash, row.setup_token_expires_at = token_hash, expires
    db.commit()
    assert client.post("/api/auth/setup-password", json={"token": token, "password": "a-fresh-password"}).status_code == 200
    db.expire_all()
    assert db.get(models.Staff, staff.id).edition_years == [2025, 2026]
