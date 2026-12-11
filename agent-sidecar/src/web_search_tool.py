"""Web search for non-Gemini agent models (2026-12-10 reasoning eval).

ADK's built-in `google_search` only runs on Gemini models, so a LiteLlm-backed
Claude or GPT agent would otherwise have no search at all and get the
"no search" prompt variants. `VendorWebSearch` gives those models a
`web_search(query)` function tool backed by their own vendor's native search:

- anthropic: the Messages API `web_search` server tool, run by a small Claude
  model (default claude-haiku-5-5) that reports what the pages say with
  citations.
- openai: the Responses API `web_search` tool, run by a small GPT model
  (default gpt-6-luna), with `url_citation` annotations and the searched
  sources included.

One instance per turn. It records the queries, the retrieved sites and the
search model's token use, so the agent.chat span and the reasoning eval see
the same data as on the Gemini grounding path. It never raises into the
turn: a failure comes back as {"error", "message"} for the model to handle.
"""
import logging
from urllib.parse import urlparse

log = logging.getLogger(__name__)

# Dynamic-filtering web search (Claude 4.6 and later, Haiku 5.5 included).
ANTHROPIC_WEB_SEARCH_TOOL = "web_search_20260318"
_ANTHROPIC_MAX_USES = 5
_ANTHROPIC_MAX_RESUMES = 3

_SEARCH_INSTRUCTIONS = (
    "You are the web-search helper for another assistant. Search the web for: {query}\n\n"
    "Report only what the pages you retrieve actually say. Give the specifics (names, numbers, costs, "
    "unlock requirements, limits such as once-per-player) and name the source of each point. If sources "
    "disagree, say so and say which says what. If you find nothing relevant, say that. Do not add anything "
    "from your own knowledge. If you run out of searches, report what you found; never mention search limits "
    "or tool errors, since the assistant would take them as the search being down."
)


def search_backend_for(model_spec: str) -> str | None:
    """The vendor search backend for an AGENT_MODEL value: "anthropic" or
    "openai" for those LiteLlm providers, None for anything else (Gemini uses
    ADK's google_search; other providers get no search)."""
    provider = (model_spec or "").strip().split("/", 1)[0].lower() if "/" in (model_spec or "") else ""
    return provider if provider in ("anthropic", "openai") else None


def _site(url: str | None) -> str | None:
    host = urlparse(url).hostname if url else None
    if host and host.startswith("www."):
        host = host[4:]
    return host


def _get(obj, name, default=None):
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


class VendorWebSearch:
    """Per-turn web search tool for a non-Gemini agent model."""

    def __init__(self, backend: str, *, model: str, client=None) -> None:
        if backend not in ("anthropic", "openai"):
            raise ValueError(f"no web search backend for {backend!r}")
        self.backend = backend
        self.model = model
        self._client = client
        self.queries: list[str] = []
        self.sources: list[str] = []
        self.search_calls = 0
        self.usage: list[dict] = []

    def _client_for(self):
        if self._client is None:
            if self.backend == "anthropic":
                import anthropic
                self._client = anthropic.AsyncAnthropic()
            else:
                import openai
                self._client = openai.AsyncOpenAI()
        return self._client

    def _record(self, queries, urls) -> None:
        for q in queries:
            if q and q not in self.queries:
                self.queries.append(q)
        for url in urls:
            site = _site(url)
            if site and site not in self.sources:
                self.sources.append(site)

    async def web_search(self, query: str) -> dict:
        """Search the web and get back what the pages say, with their sources.

        Use this for anything past your training data: patch notes, current game
        data no other tool covers, what a site says. Ask one focused question per
        call.

        Args:
          query: what to search for, as a focused search query.

        Returns:
          dict with "summary" (what the retrieved pages say), "sources"
          ([{title, url}]) and "quotes" ([{url, text}] - exact text from a page),
          or {"error", "message"} if the search failed.
        """
        if not (query or "").strip():
            return {"error": "invalid_request", "message": "query is empty"}
        try:
            if self.backend == "anthropic":
                return await self._anthropic(query.strip())
            return await self._openai(query.strip())
        except Exception as e:  # noqa: BLE001 -- a failed search must not fail the turn
            log.warning("web_search (%s/%s) failed: %s: %s", self.backend, self.model, type(e).__name__, e)
            return {"error": "search_failed", "message": f"{type(e).__name__}: {e}"}

    async def _anthropic(self, query: str) -> dict:
        client = self._client_for()
        messages = [{"role": "user", "content": _SEARCH_INSTRUCTIONS.format(query=query)}]
        tools = [{"type": ANTHROPIC_WEB_SEARCH_TOOL, "name": "web_search", "max_uses": _ANTHROPIC_MAX_USES}]
        blocks = []
        for _ in range(_ANTHROPIC_MAX_RESUMES + 1):
            resp = await client.messages.create(
                model=self.model, max_tokens=16000, tools=tools, messages=messages,
            )
            usage = _get(resp, "usage")
            self.usage.append({"model": self.model,
                               "input_tokens": _get(usage, "input_tokens", 0) or 0,
                               "output_tokens": _get(usage, "output_tokens", 0) or 0})
            stu = _get(usage, "server_tool_use")
            self.search_calls += _get(stu, "web_search_requests", 0) or 0
            content = list(_get(resp, "content", None) or [])
            blocks.extend(content)
            if _get(resp, "stop_reason") != "pause_turn":
                break
            # Resume a paused server-tool loop: send the paused turn back unchanged.
            messages = messages + [{"role": "assistant", "content": content}]

        queries, results, texts, quotes = [], [], [], []
        for b in blocks:
            kind = _get(b, "type")
            if kind == "server_tool_use" and _get(b, "name") == "web_search":
                queries.append((_get(b, "input") or {}).get("query"))
            elif kind == "web_search_tool_result":
                found = _get(b, "content")
                if isinstance(found, list):  # an error result is a single object
                    for r in found:
                        results.append({"title": _get(r, "title", "") or "", "url": _get(r, "url")})
            elif kind == "text":
                texts.append(_get(b, "text", "") or "")
                for c in _get(b, "citations", None) or []:
                    if _get(c, "cited_text"):
                        quotes.append({"url": _get(c, "url"), "text": _get(c, "cited_text")})
        results = [r for r in results if r["url"]]
        self._record(queries, [r["url"] for r in results])
        return {"summary": "".join(texts).strip(), "sources": _dedupe(results), "quotes": quotes}

    async def _openai(self, query: str) -> dict:
        client = self._client_for()
        resp = await client.responses.create(
            model=self.model,
            input=_SEARCH_INSTRUCTIONS.format(query=query),
            tools=[{"type": "web_search"}],
            include=["web_search_call.action.sources"],
            reasoning={"effort": "low"},
        )
        usage = _get(resp, "usage")
        self.usage.append({"model": self.model,
                           "input_tokens": _get(usage, "input_tokens", 0) or 0,
                           "output_tokens": _get(usage, "output_tokens", 0) or 0})
        queries, cited, searched = [], [], []
        for item in _get(resp, "output", None) or []:
            kind = _get(item, "type")
            if kind == "web_search_call":
                action = _get(item, "action")
                if _get(action, "type") == "search":
                    self.search_calls += 1
                    queries.append(_get(action, "query"))
                for s in _get(action, "sources", None) or []:
                    searched.append({"title": _get(s, "title", "") or "", "url": _get(s, "url")})
            elif kind == "message":
                for part in _get(item, "content", None) or []:
                    for a in _get(part, "annotations", None) or []:
                        if _get(a, "type") == "url_citation":
                            cited.append({"title": _get(a, "title", "") or "", "url": _get(a, "url")})
        sources = _dedupe([r for r in cited + searched if r["url"]])
        self._record(queries, [r["url"] for r in sources])
        return {"summary": (_get(resp, "output_text", "") or "").strip(), "sources": sources, "quotes": []}


def _dedupe(results: list[dict]) -> list[dict]:
    seen, out = set(), []
    for r in results:
        if r["url"] not in seen:
            seen.add(r["url"])
            out.append(r)
    return out
