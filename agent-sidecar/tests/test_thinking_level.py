"""AGENT_THINKING_LEVEL: an optional Gemini thinking level for the agent's
model requests (2026-12-09 reasoning eval). Unset keeps the model's own
default, so production behaviour does not change until it is set."""
import inspect

import pytest

import src.agent as agent
import src.observability_agent as obs_agent
from src.agent import _build_generate_content_config
from src.config import load


def _env(monkeypatch, **extra):
    monkeypatch.setenv("MONGO_URI", "mongodb://x")
    monkeypatch.setenv("SANDBOX_BASE_IMAGE", "img")
    for k, v in extra.items():
        if v is None:
            monkeypatch.delenv(k, raising=False)
        else:
            monkeypatch.setenv(k, v)


def test_thinking_level_unset_by_default(monkeypatch):
    _env(monkeypatch, AGENT_THINKING_LEVEL=None)
    assert load().agent_thinking_level is None


@pytest.mark.parametrize("raw,want", [
    ("high", "high"), ("HIGH", "high"), (" medium ", "medium"),
    ("low", "low"), ("xhigh", "xhigh"), ("minimal", "minimal"),
])
def test_thinking_level_normalised(monkeypatch, raw, want):
    _env(monkeypatch, AGENT_THINKING_LEVEL=raw)
    assert load().agent_thinking_level == want


@pytest.mark.parametrize("raw", ["", "  ", "turbo", "5"])
def test_thinking_level_blank_or_unknown_is_none(monkeypatch, raw):
    """A typo must not 400 every turn: unknown values fall back to the
    model default."""
    _env(monkeypatch, AGENT_THINKING_LEVEL=raw)
    assert load().agent_thinking_level is None


def test_generate_content_config_has_no_thinking_config_by_default():
    gcc = _build_generate_content_config(request_timeout_seconds=300)
    assert gcc.thinking_config is None


def test_generate_content_config_carries_thinking_level():
    gcc = _build_generate_content_config(request_timeout_seconds=300, thinking_level="high")
    assert str(gcc.thinking_config.thinking_level).lower().endswith("high")
    # the existing settings are untouched
    assert gcc.http_options.timeout == 300_000
    assert len(gcc.safety_settings) == 4


def test_both_agents_pass_the_configured_thinking_level():
    for mod in (agent, obs_agent):
        src = inspect.getsource(mod)
        assert "thinking_level=self._config.agent_thinking_level" in src, mod.__name__
