"""GitHub issue tools on the text agent: attached per turn bound to the turn's
user_id whatever the Star Citizen state is, the preamble rides in the
instruction only when attached, a turn that called sc_org_guides can't file
(even when both calls arrive in one event), and the count reaches the result.
The fake runner drives process_chat's real event loop the way ADK does: an
event carrying function calls is yielded first, and the tools run afterwards."""
import asyncio
import inspect
import json
import types as pytypes

import mongomock
import pytest

import src.agent as A
from src.agent import ChannelVoiceAgent
from src.config import load
from src.github_issues import GITHUB_ISSUES_PREAMBLE, GitHubIssues, IssueLedger
from src.job_template import build_job_spec

USER = "100000000000000001"
REPO = "owner/repo"
URL = "https://github.com/owner/repo/issues/9"


class _Client:
    def __init__(self):
        self.posts = []

    async def request(self, method, path, **kw):
        if method == "POST":
            self.posts.append(kw["json"])
            return {"number": 9, "html_url": URL, "title": kw["json"]["title"]}
        return []


class _Provider:
    def __init__(self, up=True):
        self._up = up
        self.enabled = True
        self.toolsets = []

    async def available(self):
        return self._up


class _SessionService:
    async def create_session(self, **kw):
        return None


def _call(name, **args):
    return pytypes.SimpleNamespace(name=name, args=args)


class _Event:
    """An ADK-shaped event: text plus (optionally) the function calls it carries."""
    grounding_metadata = None

    def __init__(self, text=None, calls=()):
        self._calls = list(calls)
        parts = [pytypes.SimpleNamespace(text=text, function_call=None)] if text else []
        self.content = pytypes.SimpleNamespace(parts=parts)

    def get_function_calls(self):
        return self._calls


def _service():
    db = mongomock.MongoClient().discord
    client = _Client()
    svc = GitHubIssues(client, IssueLedger(db), repo=REPO, per_user=3, per_day=10, per_turn=1,
                       guides_cooldown_minutes=30)
    return svc, client


def _agent(monkeypatch, *, github=None, sc_tools=None, script=(), fail=None):
    """`script`: tool names the fake model calls in ONE event, in order. The
    event is yielded first and the tools run when the loop asks for more.
    `fail`: raised by the model after the tools ran."""
    monkeypatch.setenv("MONGO_URI", "mongodb://x")
    monkeypatch.setenv("SANDBOX_BASE_IMAGE", "img")
    monkeypatch.setenv("AGENT_WEB_SEARCH_ENABLED", "false")
    captured = {"results": []}

    def fake_agent(**kw):
        captured.update(kw)
        return object()

    class _Runner:
        def __init__(self, *, agent, app_name):
            self.session_service = _SessionService()

        async def run_async(self, **kw):
            by_name = {getattr(t, "__name__", None): t for t in captured["tools"]}
            calls = []
            for name in script:
                if name == "github_create_issue":
                    calls.append(_call(name, title="Add a balance command", body="Members want it.",
                                       kind="enhancement"))
                else:
                    calls.append(_call(name))
            if calls:
                yield _Event(calls=calls)
                for c in calls:
                    fn = by_name.get(c.name)
                    if fn is not None:
                        captured["results"].append(await fn(**c.args))
            if fail is not None:
                raise fail
            yield _Event(text="done")

        async def close(self):
            return None

    monkeypatch.setattr(A, "Agent", fake_agent)
    monkeypatch.setattr(A, "InMemoryRunner", _Runner)
    monkeypatch.setattr(A, "_build_generate_content_config", lambda *_a, **_k: None)
    ag = ChannelVoiceAgent(config=load(), orchestrator=None, base_system_prompt="BASE",
                           sc_tools=sc_tools, github_issues=github)
    return ag, captured


def _chat(ag, user_id=USER, channel_id="chan1"):
    return asyncio.run(ag.process_chat(user_id=user_id, user_message="hi", system_prompt="SYS",
                                       channel_id=channel_id))


def _names(tools):
    return [getattr(t, "__name__", None) for t in tools]


def test_without_github_tools_and_instruction_are_unchanged(monkeypatch):
    ag, cap = _agent(monkeypatch)
    _chat(ag)
    assert not {"github_find_issues", "github_create_issue"} & set(_names(cap["tools"]))
    assert "GitHub" not in cap["instruction"]
    assert cap["instruction"] == ag._compose_instruction(system_prompt="SYS")


@pytest.mark.parametrize("state", ["off", "available", "unavailable"])
def test_with_github_both_tools_and_preamble_whatever_sc_state(monkeypatch, state):
    svc, _ = _service()
    provider = None if state == "off" else _Provider(up=state == "available")
    ag, cap = _agent(monkeypatch, github=svc, sc_tools=provider)
    _chat(ag)
    assert {"github_find_issues", "github_create_issue"} <= set(_names(cap["tools"]))
    assert cap["instruction"].count(GITHUB_ISSUES_PREAMBLE) == 1


def test_requester_is_the_turn_user_and_tools_take_no_identity(monkeypatch):
    svc, client = _service()
    ag, cap = _agent(monkeypatch, github=svc, script=["github_create_issue"])
    _chat(ag, user_id=USER, channel_id="chan9")
    row = svc.ledger._coll.find_one({})
    assert (row["requester_id"], row["channel_id"], row["outcome"]) == (USER, "chan9", "created")
    for fn in cap["tools"]:
        if getattr(fn, "__name__", "").startswith("github_"):
            params = set(inspect.signature(fn).parameters)
            assert not params & {"user", "user_id", "member", "requester", "repo", "channel_id"}


def test_guides_read_earlier_in_the_turn_blocks_filing(monkeypatch):
    svc, client = _service()
    ag, cap = _agent(monkeypatch, github=svc, script=["sc_org_guides", "github_create_issue"])
    _chat(ag)
    assert cap["results"][-1]["error"] == "private_source"
    assert client.posts == []


@pytest.mark.parametrize("fail", [None, RuntimeError("model down")])
def test_guides_call_blocks_the_channels_next_turn_even_if_its_turn_failed(monkeypatch, fail):
    svc, client = _service()
    ag, _ = _agent(monkeypatch, github=svc, script=["sc_org_guides"], fail=fail)
    if fail is None:
        _chat(ag)
    else:
        with pytest.raises(A.AgentLLMError):
            _chat(ag)
    ag, cap = _agent(monkeypatch, github=svc, script=["github_create_issue"])
    _chat(ag)
    assert cap["results"][-1]["error"] == "private_source" and client.posts == []
    _chat(ag, channel_id="chan2")
    assert cap["results"][-1]["url"] == URL


def test_other_sc_tools_do_not_start_the_cooldown(monkeypatch):
    svc, _ = _service()
    ag, _ = _agent(monkeypatch, github=svc, script=["sc_find_item"])
    _chat(ag)
    ag, cap = _agent(monkeypatch, github=svc, script=["github_create_issue"])
    _chat(ag)
    assert cap["results"][-1]["url"] == URL


def test_without_a_guides_call_filing_proceeds_and_counts(monkeypatch):
    svc, client = _service()
    ag, cap = _agent(monkeypatch, github=svc, script=["github_create_issue"])
    result = _chat(ag)
    assert cap["results"][-1]["url"] == URL and len(client.posts) == 1
    assert result.github_issues_created == 1


def test_count_is_zero_when_nothing_was_filed(monkeypatch):
    svc, _ = _service()
    ag, _ = _agent(monkeypatch, github=svc)
    assert _chat(ag).github_issues_created == 0
    ag, _ = _agent(monkeypatch)
    assert _chat(ag).github_issues_created == 0


def test_sandbox_job_spec_never_mentions_github_or_the_key(monkeypatch):
    monkeypatch.setenv("GITHUB_ISSUES_ENABLED", "true")
    monkeypatch.setenv("GITHUB_APP_ID", "12345")
    monkeypatch.setenv("GITHUB_APP_INSTALLATION_ID", "67890")
    monkeypatch.setenv("GITHUB_APP_PRIVATE_KEY_PATH", "/var/secrets/github-app/private-key.pem")
    spec = build_job_spec(execution_id="abc-1234", user_id="u1", image="sandbox-base:test",
                          wall_clock_seconds=300, cpu_limit="2", memory_limit="2Gi", env={},
                          namespace="discord-article-bot")
    text = json.dumps(spec).lower()
    assert "github" not in text and "private-key" not in text
