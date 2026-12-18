"""The trace store must be wired end to end, not just unit-tested.

TraceStore sat unreferenced by src/ for months while its own tests passed, so
these pin the joins: servicer -> process_chat -> tool, and the database name.
"""
import asyncio
import inspect

import mongomock

from src import agent_pb2, server as srv
from src.agent import AgentChatResult, ChannelVoiceAgent, TOOL_AVAILABILITY_PREAMBLE
from src.trace_store import TraceStore


def test_servicer_forwards_request_context_to_process_chat():
    seen = {}

    class FakeAgent:
        async def process_chat(self, **kw):
            seen.update(kw)
            return AgentChatResult(message_text="ok", execution_ids=[], any_failed=False)

    req = agent_pb2.ChatRequest(
        user_id="u", user_tag="micro", channel_id="c", guild_id="g", interaction_id="i", user_message="hi",
    )
    asyncio.run(srv.AgentServicer(FakeAgent()).Chat(req, None))
    assert {k: seen[k] for k in ("user_tag", "channel_id", "guild_id", "interaction_id")} == {
        "user_tag": "micro", "channel_id": "c", "guild_id": "g", "interaction_id": "i",
    }


def test_agent_hands_its_store_and_context_to_the_tool(monkeypatch):
    import src.agent as agent_mod
    seen = {}

    class Stop(Exception):
        pass

    def fake_tool(**kw):
        seen.update(kw)
        raise Stop

    monkeypatch.setattr(agent_mod, "RunInSandboxTool", fake_tool)

    class Cfg:
        sandbox_agent_turn_call_budget = 8

    store = object()
    ag = ChannelVoiceAgent(config=Cfg(), orchestrator=None, base_system_prompt="B", trace_store=store)
    try:
        asyncio.run(ag.process_chat(
            user_id="u", user_message="hi", user_tag="t", channel_id="c", guild_id="g", interaction_id="i",
        ))
    except Stop:
        pass
    assert seen["trace_store"] is store
    assert (seen["user_tag"], seen["channel_id"], seen["guild_id"], seen["interaction_id"]) == ("t", "c", "g", "i")


def test_serve_builds_the_store_on_the_configured_database():
    src = inspect.getsource(srv.serve)
    assert "trace_store=trace_store" in src
    assert "config.mongo_db_name" in src
    assert "get_default_database" not in src


def test_database_defaults_to_the_one_the_bot_reads(monkeypatch):
    # Must equal services/MongoService.js `client.db('discord')`; the URI's own
    # path is `discord-bot`, which the bot never reads.
    from src.config import load
    monkeypatch.setenv("MONGO_URI", "mongodb://h/discord-bot")
    monkeypatch.setenv("SANDBOX_BASE_IMAGE", "x")
    monkeypatch.delenv("MONGO_DB_NAME", raising=False)
    assert load().mongo_db_name == "discord"


def test_indexes_cover_the_bot_lookup():
    db = mongomock.MongoClient()["discord"]
    TraceStore(db).ensure_indexes()
    assert any(ix["key"] == [("execution_id", 1)] for ix in db.sandbox_executions.index_information().values())


def test_preamble_has_honest_handoff_rules():
    text = " ".join(TOOL_AVAILABILITY_PREAMBLE.split())
    assert "auto-attached" not in text
    assert "🔍" in text
    assert "ready for review" in text
    assert "Sandbox run records" in text
