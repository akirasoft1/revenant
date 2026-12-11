"""Non-Gemini agent models (Claude / GPT through LiteLlm) get the vendor
web_search function tool, the search-aware prompt naming that tool, and the
configured reasoning effort passed straight to LiteLlm (2026-12-10)."""
import asyncio

import pytest
from google.adk.tools import google_search

import src.agent as A
import src.web_search_tool as W
from src.agent import ChannelVoiceAgent, _build_generate_content_config, _build_model
from src.config import load


def _env(monkeypatch, **extra):
    monkeypatch.setenv("MONGO_URI", "mongodb://x")
    monkeypatch.setenv("SANDBOX_BASE_IMAGE", "img")
    for k, v in extra.items():
        if v is None:
            monkeypatch.delenv(k, raising=False)
        else:
            monkeypatch.setenv(k, v)


# --- config ------------------------------------------------------------------

def test_search_model_defaults(monkeypatch):
    _env(monkeypatch, AGENT_SEARCH_MODEL_ANTHROPIC=None, AGENT_SEARCH_MODEL_OPENAI=None)
    cfg = load()
    assert cfg.agent_search_model_anthropic == "claude-haiku-5-5"
    assert cfg.agent_search_model_openai == "gpt-6-luna"


def test_search_models_overridable(monkeypatch):
    _env(monkeypatch, AGENT_SEARCH_MODEL_ANTHROPIC="claude-sonnet-5-5", AGENT_SEARCH_MODEL_OPENAI="gpt-6.2-sol")
    cfg = load()
    assert (cfg.agent_search_model_anthropic, cfg.agent_search_model_openai) == ("claude-sonnet-5-5", "gpt-6.2-sol")


# --- model build -------------------------------------------------------------

def test_litellm_model_gets_reasoning_effort_from_thinking_level(monkeypatch):
    _env(monkeypatch, AGENT_THINKING_LEVEL="high")
    m = _build_model("anthropic/claude-sonnet-5-5", load())
    assert m._additional_args.get("reasoning_effort") == "high"


def test_litellm_model_without_thinking_level_sends_no_effort(monkeypatch):
    _env(monkeypatch, AGENT_THINKING_LEVEL=None)
    m = _build_model("openai/gpt-6.2-sol", load())
    assert "reasoning_effort" not in m._additional_args


# --- per-turn wiring ---------------------------------------------------------

class _Part:
    def __init__(self, text):
        self.text = text
        self.function_call = None


class _Event:
    def __init__(self, text):
        self.content = type("C", (), {"parts": [_Part(text)]})()
        self.grounding_metadata = None


class _SessionService:
    async def create_session(self, **kw):
        return None


def _runner(events, on_run=None):
    class _R:
        def __init__(self, *, agent, app_name):
            self.session_service = _SessionService()

        async def run_async(self, **kw):
            if on_run:
                await on_run()
            for e in events:
                yield e

        async def close(self):
            return None
    return _R


class _FakeSearch:
    instances = []

    def __init__(self, backend, *, model, client=None):
        self.backend, self.model = backend, model
        self.queries, self.sources, self.search_calls, self.usage = [], [], 0, []
        _FakeSearch.instances.append(self)

    async def web_search(self, query: str) -> dict:
        return {}


def _setup(monkeypatch, model, *, web="true", level=None, on_run=None):
    _env(monkeypatch, AGENT_MODEL=model, AGENT_WEB_SEARCH_ENABLED=web, AGENT_THINKING_LEVEL=level)
    cap, gcc = {}, {}

    def fake_agent(**kw):
        cap.update(kw)
        return object()

    def fake_gcc(*a, **kw):
        gcc.update(kw)
        return None
    _FakeSearch.instances = []
    monkeypatch.setattr(A, "Agent", fake_agent)
    monkeypatch.setattr(A, "InMemoryRunner", _runner([_Event("reply")], on_run))
    monkeypatch.setattr(A, "_build_generate_content_config", fake_gcc)
    monkeypatch.setattr(A, "VendorWebSearch", _FakeSearch)
    return ChannelVoiceAgent(config=load(), orchestrator=None, base_system_prompt="BASE"), cap, gcc


def _chat(ag):
    return asyncio.run(ag.process_chat(user_id="u", user_message="hi", system_prompt="SYS"))


@pytest.mark.parametrize("model,backend,search_model", [
    ("anthropic/claude-sonnet-5-5", "anthropic", "claude-haiku-5-5"),
    ("openai/gpt-6.2-sol", "openai", "gpt-6-luna"),
])
def test_vendor_search_attached_and_named_in_prompt(monkeypatch, model, backend, search_model):
    ag, cap, _ = _setup(monkeypatch, model)
    _chat(ag)
    (ws,) = _FakeSearch.instances
    assert (ws.backend, ws.model) == (backend, search_model)
    assert google_search not in cap["tools"]
    assert any(getattr(t, "__name__", "") == "web_search" for t in cap["tools"])
    assert "web_search" in cap["instruction"]
    assert "google_search" not in cap["instruction"]


def test_vendor_search_off_when_flag_off(monkeypatch):
    ag, cap, _ = _setup(monkeypatch, "anthropic/claude-sonnet-5-5", web="false")
    _chat(ag)
    assert _FakeSearch.instances == []
    assert not any(getattr(t, "__name__", "") == "web_search" for t in cap["tools"])


def test_gemini_keeps_google_search_and_no_vendor_tool(monkeypatch):
    ag, cap, _ = _setup(monkeypatch, "gemini-3.8-flash")
    _chat(ag)
    assert google_search in cap["tools"] and _FakeSearch.instances == []


def test_thinking_config_only_sent_to_gemini(monkeypatch):
    ag, _, gcc = _setup(monkeypatch, "anthropic/claude-sonnet-5-5", level="high")
    _chat(ag)
    assert gcc.get("thinking_level") is None
    ag, _, gcc = _setup(monkeypatch, "gemini-4-hydrogen", level="high")
    _chat(ag)
    assert gcc.get("thinking_level") == "high"


def test_vendor_search_results_land_on_the_chat_result(monkeypatch):
    async def searched():
        ws = _FakeSearch.instances[0]
        ws.queries, ws.sources, ws.search_calls = ["wikelo favors"], ["dumpers-repo.com"], 2
        ws.usage = [{"model": "claude-haiku-5-5", "input_tokens": 10, "output_tokens": 2}]
    ag, _, _ = _setup(monkeypatch, "anthropic/claude-sonnet-5-5", on_run=searched)
    r = _chat(ag)
    assert r.web_search_queries == 2
    assert r.web_search_query_list == ["wikelo favors"]
    assert r.web_search_sources == ["dumpers-repo.com"]
    assert r.grounded_ratio is None  # no grounding supports off Gemini
    assert r.aux_usage == [{"model": "claude-haiku-5-5", "input_tokens": 10, "output_tokens": 2}]


def test_search_backend_helper_is_the_one_in_agent():
    assert A.search_backend_for is W.search_backend_for


def test_generate_content_config_thinking_param_unchanged():
    # still accepted for Gemini; None means no thinking_config
    assert _build_generate_content_config(thinking_level=None).thinking_config is None


# --- request bounds on the LiteLlm path (2026-12-11, before the GPT switch) ---

def test_litellm_model_gets_request_timeout_and_retries(monkeypatch):
    """The Gemini path bounds each request (http_options timeout +
    TimeoutRetryingGemini) and retries 429/5xx in the SDK; neither applies to
    LiteLlm, so a hung OpenAI request would only end at the 540 s turn limit.
    The same knobs are passed to litellm instead."""
    _env(monkeypatch, AGENT_REQUEST_TIMEOUT_SECONDS="300", AGENT_RETRY_ATTEMPTS="5")
    m = _build_model("openai/gpt-6.2-sol", load())
    assert m._additional_args.get("timeout") == 300.0
    assert m._additional_args.get("num_retries") == 4  # attempts include the first call


def test_litellm_model_without_timeout_sends_none(monkeypatch):
    _env(monkeypatch, AGENT_REQUEST_TIMEOUT_SECONDS="0", AGENT_RETRY_ATTEMPTS="1")
    m = _build_model("openai/gpt-6.2-sol", load())
    assert "timeout" not in m._additional_args
    assert m._additional_args.get("num_retries") == 0
