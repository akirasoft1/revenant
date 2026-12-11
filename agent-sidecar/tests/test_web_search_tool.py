"""web_search for non-Gemini agent models (2026-12-10 reasoning eval):
ADK's google_search only runs on Gemini, so Claude / GPT candidates get a
`web_search(query)` function tool backed by their own vendor's native search.
It records what was searched and which sites came back, exactly like the
Gemini grounding path, and never raises into the turn."""
import asyncio
from types import SimpleNamespace as NS

import pytest

from src.web_search_tool import VendorWebSearch, search_backend_for


@pytest.mark.parametrize("spec,want", [
    ("anthropic/claude-sonnet-5-5", "anthropic"),
    ("openai/gpt-6.2-sol", "openai"),
    ("gemini-3.8-flash", None),
    ("gemini/gemini-4-neon", None),
    ("ollama/llama", None),
    ("", None),
])
def test_search_backend_for(spec, want):
    assert search_backend_for(spec) == want


# --- Anthropic backend -----------------------------------------------------

def _anthropic_response(stop="end_turn"):
    return NS(
        stop_reason=stop,
        content=[
            NS(type="server_tool_use", name="web_search", input={"query": "wikelo favors"}),
            NS(type="web_search_tool_result", content=[
                NS(type="web_search_result", url="https://dumpers-repo.com/wikelo", title="Wikelo"),
                NS(type="web_search_result", url="https://www.reddit.com/r/x", title="thread"),
            ]),
            NS(type="text", text="Pulse Plus costs 4 favors.", citations=[
                NS(url="https://dumpers-repo.com/wikelo", title="Wikelo", cited_text="Hand in 4×Wikelo Favor"),
            ]),
        ],
        usage=NS(input_tokens=1200, output_tokens=300, server_tool_use=NS(web_search_requests=1)),
    )


class _FakeAnthropic:
    def __init__(self, responses):
        self._responses = list(responses)
        self.requests = []
        self.messages = self

    async def create(self, **kw):
        self.requests.append(kw)
        return self._responses.pop(0)


def test_anthropic_search_records_queries_sources_and_usage():
    client = _FakeAnthropic([_anthropic_response()])
    ws = VendorWebSearch("anthropic", model="claude-haiku-5-5", client=client)
    out = asyncio.run(ws.web_search("wikelo favors"))
    assert out["summary"] == "Pulse Plus costs 4 favors."
    assert out["sources"] == [
        {"title": "Wikelo", "url": "https://dumpers-repo.com/wikelo"},
        {"title": "thread", "url": "https://www.reddit.com/r/x"},
    ]
    assert out["quotes"] == [{"url": "https://dumpers-repo.com/wikelo", "text": "Hand in 4×Wikelo Favor"}]
    assert ws.queries == ["wikelo favors"]
    assert ws.sources == ["dumpers-repo.com", "reddit.com"]
    assert ws.search_calls == 1
    assert ws.usage == [{"model": "claude-haiku-5-5", "input_tokens": 1200, "output_tokens": 300}]
    req = client.requests[0]
    assert req["model"] == "claude-haiku-5-5"
    assert req["tools"][0]["type"].startswith("web_search_")
    assert "wikelo favors" in req["messages"][0]["content"]


def test_anthropic_pause_turn_is_resumed_with_the_paused_content():
    client = _FakeAnthropic([_anthropic_response(stop="pause_turn"), _anthropic_response()])
    ws = VendorWebSearch("anthropic", model="m", client=client)
    asyncio.run(ws.web_search("q"))
    assert len(client.requests) == 2
    assert client.requests[1]["messages"][-1]["role"] == "assistant"
    assert ws.search_calls == 2


# --- OpenAI backend --------------------------------------------------------

class _FakeOpenAI:
    def __init__(self, response=None, exc=None):
        self._response, self._exc = response, exc
        self.requests = []
        self.responses = self

    async def create(self, **kw):
        self.requests.append(kw)
        if self._exc:
            raise self._exc
        return self._response


def _openai_response():
    return NS(
        output=[
            NS(type="web_search_call", action=NS(type="search", query="vendetta hmg shop",
                                                 sources=[NS(url="https://uexcorp.space/x")])),
            NS(type="web_search_call", action=NS(type="open_page", query=None, sources=None)),
            NS(type="message", content=[NS(type="output_text", text="Not sold in shops.", annotations=[
                NS(type="url_citation", url="https://star-citizen.wiki/Vendetta", title="Vendetta HMG"),
            ])]),
        ],
        output_text="Not sold in shops.",
        usage=NS(input_tokens=900, output_tokens=150),
    )


def test_openai_search_records_queries_sources_and_usage():
    client = _FakeOpenAI(_openai_response())
    ws = VendorWebSearch("openai", model="gpt-6-luna", client=client)
    out = asyncio.run(ws.web_search("vendetta hmg shop"))
    assert out["summary"] == "Not sold in shops."
    assert out["sources"] == [{"title": "Vendetta HMG", "url": "https://star-citizen.wiki/Vendetta"},
                              {"title": "", "url": "https://uexcorp.space/x"}]
    assert ws.queries == ["vendetta hmg shop"]
    assert ws.sources == ["star-citizen.wiki", "uexcorp.space"]
    assert ws.search_calls == 1  # open_page is not a search
    assert ws.usage == [{"model": "gpt-6-luna", "input_tokens": 900, "output_tokens": 150}]
    req = client.requests[0]
    assert req["tools"] == [{"type": "web_search"}]
    assert "web_search_call.action.sources" in req["include"]


def test_backend_error_is_returned_not_raised():
    ws = VendorWebSearch("openai", model="m", client=_FakeOpenAI(exc=RuntimeError("boom")))
    out = asyncio.run(ws.web_search("q"))
    assert out["error"] == "search_failed" and "boom" in out["message"]
    assert ws.queries == [] and ws.search_calls == 0


def test_blank_query_is_rejected_without_a_call():
    client = _FakeOpenAI(_openai_response())
    ws = VendorWebSearch("openai", model="m", client=client)
    out = asyncio.run(ws.web_search("   "))
    assert out["error"] == "invalid_request" and client.requests == []


def test_unknown_backend_rejected():
    with pytest.raises(ValueError):
        VendorWebSearch("ollama", model="m", client=object())
