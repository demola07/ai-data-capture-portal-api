"""Ask the data: the read-only tools and the question loop (Claude is faked)."""
import json
from types import SimpleNamespace

from anthropic.types import TextBlock, ToolUseBlock

import pytest

from app.services import assistant



@pytest.fixture()
def as_role(make_staff, login):
    def _as(role: str):
        staff, pw = make_staff(role)
        return staff, login(staff.email, pw)

    return _as


COUNSEL = {"name": "Tolu Ade", "phone_number": "08031234567", "counselling_reason": "Struggling with exams and school fees", "topics": ["Academics"]}


def test_counts_group_and_filter(client, db):
    for i in range(3):
        client.post("/api/public/counselling-requests", json={**COUNSEL, "name": f"Tolu Ade {i}", "state": "Lagos" if i else "Oyo"})
    by_state = assistant.count_records(db, "counsellee", filters={"name_contains": "tolu ade"}, group_by="state")
    assert by_state["total"] == 3 and by_state["groups"]["Lagos"] == 2 and by_state["groups"]["Oyo"] == 1
    by_topic = assistant.count_records(db, "counsellee", filters={"name_contains": "tolu ade"}, group_by="topic")
    assert by_topic["groups"]["Academics"] == 3
    assert assistant.count_records(db, "counsellee", filters={"name_contains": "tolu ade", "assigned_to": "unassigned"})["count"] == 3
    assert assistant.count_records(db, "convert", edition=2025)["count"] >= 1


def test_lists_leave_out_contact_details_and_what_people_wrote(client, db):
    client.post("/api/public/counselling-requests", json={**COUNSEL, "email": "tolu@example.com"})
    out = assistant.list_records(db, "counsellee", filters={"name_contains": "tolu"}, sort="urgency")
    text = str(out)
    assert out["records"] and "08031234567" not in text and "tolu@example.com" not in text and "exams" not in text


def test_bad_calls_come_back_as_errors(db):
    with pytest.raises(assistant.ToolError):
        assistant.count_records(db, "convert", filters={"password": "x"})
    with pytest.raises(assistant.ToolError):
        assistant.count_records(db, "convert", group_by="email")
    with pytest.raises(assistant.ToolError):
        assistant.edition_overview(db, edition=1990)
    assert assistant.edition_overview(db)["edition"] == 2026
    assert assistant.team_caseload(db)["team"] is not None
    assert "latest" in assistant.recent_activity(db, days=3)
    assert any(e["year"] == 2026 for e in assistant.list_editions(db)["editions"])


class _FakeClient:
    """Asks for one tool, then answers from its result."""

    def __init__(self, *a, **k):
        self.calls = []
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kw):
        self.calls.append(kw)
        json.dumps(kw["messages"])  # what goes back to Claude must be plain JSON, not SDK objects
        if len(self.calls) == 1:
            return SimpleNamespace(stop_reason="tool_use", content=[TextBlock(type="text", text="Let me check."), ToolUseBlock(type="tool_use", id="t1", name="edition_overview", input={})])
        assert kw["messages"][-2]["content"][1] == {"type": "tool_use", "id": "t1", "name": "edition_overview", "input": {}}
        result = kw["messages"][-1]["content"][0]
        assert result["type"] == "tool_result" and '"edition": 2026' in result["content"]
        return SimpleNamespace(stop_reason="end_turn", content=[TextBlock(type="text", text="YMR 2026 has plenty of converts.")])


def test_ask_runs_tools_and_answers(client, as_role, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setattr(assistant.anthropic, "Anthropic", _FakeClient)
    _, h = as_role("super-admin")
    r = client.post("/api/assistant/ask", json={"messages": [{"role": "user", "content": "How many converts so far?"}]}, headers=h)
    assert r.status_code == 200, r.text
    assert r.json() == {"reply": "YMR 2026 has plenty of converts.", "tools": ["edition_overview"]}


def test_ask_is_for_super_admins_only(client, as_role):
    for role in ("user", "admin"):
        _, h = as_role(role)
        assert client.post("/api/assistant/ask", json={"messages": [{"role": "user", "content": "hi"}]}, headers=h).status_code == 403
