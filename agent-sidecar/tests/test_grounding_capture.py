"""Grounding capture (2026-12-09 Wikelo incident): the agent records WHAT it
searched for, WHICH sources came back, and how much of its final reply those
sources back up -- not just how many queries ran -- so a turn that searched
and then answered past its sources is visible in a trace."""
import asyncio

import src.agent as A
from src.agent import ChannelVoiceAgent, _grounded_ratio
from src.config import load


# --- _grounded_ratio (pure) -------------------------------------------------

class _Seg:
    def __init__(self, start, end):
        self.start_index = start
        self.end_index = end


class _Support:
    def __init__(self, start, end):
        self.segment = _Seg(start, end)


def test_ratio_none_without_text():
    assert _grounded_ratio("", [_Support(0, 3)]) is None


def test_ratio_zero_when_no_supports():
    assert _grounded_ratio("hello world", []) == 0.0
    assert _grounded_ratio("hello world", None) == 0.0


def test_ratio_counts_bytes_and_merges_overlaps():
    text = "0123456789"  # 10 bytes
    # [0,4) and [2,6) overlap -> [0,6); plus [8,10) -> 8 of 10 bytes
    sups = [_Support(0, 4), _Support(2, 6), _Support(8, 10)]
    assert _grounded_ratio(text, sups) == 0.8


def test_ratio_never_exceeds_one_with_duplicate_segments():
    text = "abcd"
    assert _grounded_ratio(text, [_Support(0, 4), _Support(0, 4), _Support(0, 9)]) == 1.0


def test_ratio_is_byte_based_for_multibyte_text():
    text = "é" * 5  # 10 UTF-8 bytes
    assert _grounded_ratio(text, [_Support(0, 5)]) == 0.5


def test_ratio_missing_start_index_means_zero():
    sup = _Support(None, 4)
    assert _grounded_ratio("abcdefgh", [sup]) == 0.5


# --- process_chat plumbing --------------------------------------------------

class _Part:
    def __init__(self, text=None):
        self.text = text
        self.function_call = None


class _Content:
    def __init__(self, parts):
        self.parts = parts


class _Web:
    def __init__(self, domain, uri="https://x/y"):
        self.domain = domain
        self.uri = uri
        self.title = domain


class _Chunk:
    def __init__(self, domain):
        self.web = _Web(domain)


class _GM:
    def __init__(self, queries=None, domains=None, supports=None):
        self.web_search_queries = queries
        self.grounding_chunks = [_Chunk(d) for d in (domains or [])]
        self.grounding_supports = supports


class _Event:
    def __init__(self, text=None, gm=None):
        self.content = _Content([_Part(text)]) if text is not None else None
        self.grounding_metadata = gm


class _SessionService:
    async def create_session(self, **kw):
        return None


def _runner_factory(events):
    class _Runner:
        def __init__(self, *, agent, app_name):
            self.session_service = _SessionService()

        async def run_async(self, **kw):
            for e in events:
                yield e

        async def close(self):
            return None
    return _Runner


def _run(monkeypatch, events):
    monkeypatch.setenv("MONGO_URI", "mongodb://x")
    monkeypatch.setenv("SANDBOX_BASE_IMAGE", "img")
    monkeypatch.setenv("AGENT_MODEL", "gemini-3.8-flash")
    monkeypatch.setattr(A, "Agent", lambda **kw: object())
    monkeypatch.setattr(A, "InMemoryRunner", _runner_factory(events))
    monkeypatch.setattr(A, "_build_generate_content_config", lambda *_a, **_k: None)
    ag = ChannelVoiceAgent(config=load(), orchestrator=None, base_system_prompt="BASE")
    return asyncio.run(ag.process_chat(user_id="u", user_message="hi", system_prompt="SYS"))


def test_no_search_leaves_grounding_empty(monkeypatch):
    r = _run(monkeypatch, [_Event("plain reply")])
    assert r.web_search_queries == 0
    assert r.web_search_query_list == []
    assert r.web_search_sources == []
    assert r.grounded_ratio is None


def test_queries_and_sources_are_recorded_in_order_deduped(monkeypatch):
    text = "0123456789"
    r = _run(monkeypatch, [
        _Event(None, _GM(queries=["wikelo favors"], domains=["timesaver.gg"])),
        _Event(text, _GM(queries=["wikelo rep", "wikelo favors"],
                         domains=["expcarry.com", "timesaver.gg"],
                         supports=[_Support(0, 5)])),
    ])
    assert r.web_search_queries == 3  # count keeps its old meaning (all issued)
    assert r.web_search_query_list == ["wikelo favors", "wikelo rep"]
    assert r.web_search_sources == ["timesaver.gg", "expcarry.com"]
    assert r.grounded_ratio == 0.5


def test_ratio_comes_from_the_event_that_carried_the_final_text(monkeypatch):
    r = _run(monkeypatch, [
        _Event("draft", _GM(queries=["q"], domains=["a.com"], supports=[_Support(0, 5)])),
        _Event("final answer", None),  # final text, no grounding of its own
    ])
    assert r.message_text == "final answer"
    assert r.grounded_ratio == 0.0  # searched, but the final reply is unsupported


def test_source_without_domain_falls_back_to_uri_host(monkeypatch):
    chunk = _Chunk(None)
    chunk.web.uri = "https://vertexaisearch.cloud.google.com/grounding-api-redirect/abc"
    gm = _GM(queries=["q"])
    gm.grounding_chunks = [chunk]
    r = _run(monkeypatch, [_Event("x", gm)])
    assert r.web_search_sources == ["vertexaisearch.cloud.google.com"]


# --- token usage (for the reasoning eval's cost comparison) ----------------

class _Usage:
    def __init__(self, prompt, out, thoughts):
        self.prompt_token_count = prompt
        self.candidates_token_count = out
        self.thoughts_token_count = thoughts


def test_token_usage_is_summed_across_model_calls(monkeypatch):
    e1 = _Event(None, None)
    e1.usage_metadata = _Usage(1000, 50, 400)
    e2 = _Event("final", None)
    e2.usage_metadata = _Usage(1500, 200, None)
    r = _run(monkeypatch, [e1, e2])
    assert (r.input_tokens, r.output_tokens, r.thinking_tokens) == (2500, 250, 400)


def test_token_usage_zero_when_events_carry_none(monkeypatch):
    r = _run(monkeypatch, [_Event("x", None)])
    assert (r.input_tokens, r.output_tokens, r.thinking_tokens) == (0, 0, 0)
