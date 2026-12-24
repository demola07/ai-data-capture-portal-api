"""Uploads to the AI card reader are counted per person and kept to one activity line per drop."""
import io

import pytest

from app import models
from app.services import ai_extraction


@pytest.fixture(autouse=True)
def clean(db):
    def wipe():
        db.query(models.CaptureUpload).delete()
        db.query(models.ActivityLog).filter(models.ActivityLog.action == "uploaded").delete()
        db.commit()
    wipe()
    yield
    wipe()


@pytest.fixture
def reader(monkeypatch):
    """Cards whose file name starts with 'bad' can't be read; the rest read as Ada Obi."""
    async def fake(files, model=None):
        return [{"error": "Couldn't read this card.", "file": f.filename} if f.filename.startswith("bad") else {"name": "Ada Obi", "online": False} for f in files]
    monkeypatch.setattr(ai_extraction, "process_batch", fake)


def upload(client, headers, name, batch):
    return client.post("/api/capture/extract", files={"files": (name, io.BytesIO(b"x"), "image/jpeg")}, data={"edition": "2026", "batch": batch}, headers=headers)


def test_uploads_are_counted_per_person_on_one_activity_line(client, make_staff, login, reader, db):
    ade, apw = make_staff("user")
    bola, bpw = make_staff("admin")
    a, b = login(ade.email, apw), login(bola.email, bpw)

    for name in ("c1.jpg", "c2.jpg", "bad3.jpg"):
        upload(client, a, name, "drop-1")
    assert upload(client, a, "bad4.jpg", "drop-2").status_code == 422
    assert upload(client, b, "c5.jpg", "drop-9").status_code == 200

    lines = db.query(models.ActivityLog).filter(models.ActivityLog.action == "uploaded").order_by(models.ActivityLog.id).all()
    assert [(l.actor, l.target) for l in lines] == [
        (ade.name, "3 cards (1 couldn't be read)"),
        (ade.name, "1 card (1 couldn't be read)"),
        (bola.name, "1 card"),
    ]

    stats = client.get("/api/capture/stats?edition=2026", headers=b).json()
    assert stats["cards"] == 5 and stats["failed"] == 2
    assert stats["people"] == [{"name": ade.name, "cards": 4, "failed": 2}, {"name": bola.name, "cards": 1, "failed": 0}]
    assert client.get("/api/capture/stats", headers=a).status_code == 403  # counsellors can't see the numbers
