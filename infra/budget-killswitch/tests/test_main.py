"""Budget kill switch: disable the AI APIs when month-to-date cost passes the cap.

The budget publishes {costAmount, budgetAmount, costIntervalStart, ...} to
Pub/Sub several times a day; the function compares cost with the cap and
disables each configured service that is still enabled.
"""
import base64
import json
from types import SimpleNamespace

import pytest

import main


class FakeUsage:
    def __init__(self, enabled):
        self.enabled = set(enabled)
        self.disabled = []

    def is_enabled(self, project, service):
        return service in self.enabled

    def disable(self, project, service):
        self.disabled.append((project, service))
        self.enabled.discard(service)


def event(cost, budget=50.0, start="2026-12-01T08:00:00Z"):
    payload = {
        "budgetDisplayName": "revenant-discord-bot-2 AI cap",
        "costAmount": cost,
        "budgetAmount": budget,
        "currencyCode": "USD",
        "costIntervalStart": start,
    }
    data = base64.b64encode(json.dumps(payload).encode()).decode()
    return SimpleNamespace(data={"message": {"data": data}})


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("TARGET_PROJECT", "revenant-discord-bot-2")
    monkeypatch.setenv("KILL_SERVICES", "aiplatform.googleapis.com,generativelanguage.googleapis.com")
    monkeypatch.delenv("KILL_OFFSET_USD", raising=False)
    monkeypatch.delenv("KILL_OFFSET_INTERVAL", raising=False)


def test_under_cap_disables_nothing(env):
    u = FakeUsage({"aiplatform.googleapis.com", "generativelanguage.googleapis.com"})
    assert main.decide_and_act(event(49.99), u)["action"] == "none"
    assert u.disabled == []


def test_at_or_over_cap_disables_both_ai_apis(env):
    u = FakeUsage({"aiplatform.googleapis.com", "generativelanguage.googleapis.com"})
    r = main.decide_and_act(event(50.0), u)
    assert r["action"] == "disabled"
    assert sorted(s for _, s in u.disabled) == [
        "aiplatform.googleapis.com",
        "generativelanguage.googleapis.com",
    ]
    assert all(p == "revenant-discord-bot-2" for p, _ in u.disabled)


def test_already_disabled_is_idempotent(env):
    u = FakeUsage(set())
    r = main.decide_and_act(event(500.0), u)
    assert r["action"] == "already_disabled"
    assert u.disabled == []


def test_only_configured_services_are_touched(env):
    u = FakeUsage({"aiplatform.googleapis.com", "run.googleapis.com", "firestore.googleapis.com"})
    main.decide_and_act(event(999.0), u)
    assert [s for _, s in u.disabled] == ["aiplatform.googleapis.com"]


def test_offset_raises_cap_only_for_its_interval(env, monkeypatch):
    # November already carries the fraud: cap = 50 + offset for that month only.
    monkeypatch.setenv("KILL_OFFSET_USD", "400")
    monkeypatch.setenv("KILL_OFFSET_INTERVAL", "2026-11")
    u = FakeUsage({"aiplatform.googleapis.com"})
    assert main.decide_and_act(event(420.0, start="2026-11-01T07:00:00Z"), u)["action"] == "none"
    assert main.decide_and_act(event(450.0, start="2026-11-01T07:00:00Z"), u)["action"] == "disabled"
    u2 = FakeUsage({"aiplatform.googleapis.com"})
    # December: the offset no longer applies.
    assert main.decide_and_act(event(60.0, start="2026-12-01T08:00:00Z"), u2)["action"] == "disabled"


def test_malformed_message_never_disables(env):
    u = FakeUsage({"aiplatform.googleapis.com"})
    bad = SimpleNamespace(data={"message": {"data": base64.b64encode(b"not json").decode()}})
    assert main.decide_and_act(bad, u)["action"] == "ignored"
    assert u.disabled == []


def test_missing_target_project_refuses(monkeypatch):
    monkeypatch.delenv("TARGET_PROJECT", raising=False)
    with pytest.raises(RuntimeError):
        main.decide_and_act(event(999.0), FakeUsage({"aiplatform.googleapis.com"}))
