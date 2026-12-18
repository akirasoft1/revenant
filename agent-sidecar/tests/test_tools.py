import pytest

from src.tools import RunInSandboxTool, ToolBudgetExceeded


class FakeOrch:
    def __init__(self):
        self.calls = []

    async def run(self, *, user_id, language, code, stdin, env):
        self.calls.append((user_id, language, code, stdin, env))
        from src.orchestrator import OrchestratorResult
        return OrchestratorResult(
            execution_id=f"exec-{len(self.calls)}",
            exit_code=0, stdout="ok", stderr="", stdout_truncated=False,
            stderr_truncated=False, duration_ms=10, schedule_wait_ms=5,
            timed_out=False, oom_killed=False, orchestrator_error=None,
            egress_events=[], pod_name="p", node_name=None,
        )


async def test_tool_calls_orchestrator():
    orch = FakeOrch()
    tool = RunInSandboxTool(orch=orch, user_id="u1", call_budget=8)
    result = await tool.run(language="python", code="print(1)", stdin=None, env=None)
    assert result["exit_code"] == 0
    assert result["stdout"] == "ok"
    assert orch.calls == [("u1", "python", "print(1)", None, {})]


async def test_tool_enforces_call_budget():
    orch = FakeOrch()
    tool = RunInSandboxTool(orch=orch, user_id="u1", call_budget=2)
    await tool.run(language="bash", code="echo 1", stdin=None, env=None)
    await tool.run(language="bash", code="echo 2", stdin=None, env=None)
    with pytest.raises(ToolBudgetExceeded):
        await tool.run(language="bash", code="echo 3", stdin=None, env=None)


async def test_tool_records_execution_ids():
    orch = FakeOrch()
    tool = RunInSandboxTool(orch=orch, user_id="u1", call_budget=8)
    await tool.run(language="bash", code="x", stdin=None, env=None)
    await tool.run(language="bash", code="y", stdin=None, env=None)
    assert tool.execution_ids == ["exec-1", "exec-2"]


async def test_user_concurrency_cap_returns_minus_two():
    from src.orchestrator import UserConcurrencyCap
    class CappedOrch(FakeOrch):
        async def run(self, **kw):
            raise UserConcurrencyCap()
    tool = RunInSandboxTool(orch=CappedOrch(), user_id="u1", call_budget=8)
    result = await tool.run(language="bash", code="x", stdin=None, env=None)
    assert result["exit_code"] == -2
    assert result["error"] == "user_concurrency_cap"


# --- trace persistence (2026-12-18 /balance incident: code was lost) ---

class FakeStore:
    def __init__(self, exc=None, delay=0):
        self.records, self._exc, self._delay = [], exc, delay

    async def record(self, rec):
        import asyncio
        if self._delay:
            await asyncio.sleep(self._delay)
        if self._exc:
            raise self._exc
        self.records.append(rec)


async def test_tool_persists_each_execution_with_code_and_context():
    store = FakeStore()
    tool = RunInSandboxTool(
        orch=FakeOrch(), user_id="u1", call_budget=8, trace_store=store,
        user_tag="micro", channel_id="c1", guild_id="g1", interaction_id="i1",
    )
    await tool.run(language="python", code="print(1)", stdin="in", env={"K": "secret"})
    await tool.run(language="bash", code="echo 2")
    first, second = store.records
    assert (first.execution_id, first.code, first.stdin, first.stdout) == ("exec-1", "print(1)", "in", "ok")
    assert (first.user_tag, first.channel_id, first.guild_id, first.parent_interaction_id) == ("micro", "c1", "g1", "i1")
    assert first.env_keys == ["K"]
    assert [first.agent_turn_index, second.agent_turn_index] == [0, 1]


async def test_persistence_failure_is_logged_and_never_fails_the_run(caplog):
    tool = RunInSandboxTool(
        orch=FakeOrch(), user_id="u1", call_budget=8, trace_store=FakeStore(exc=RuntimeError("mongo down")),
    )
    result = await tool.run(language="python", code="x")
    assert result["stdout"] == "ok"
    assert "exec-1" in caplog.text and "mongo down" in caplog.text


async def test_slow_persistence_is_bounded(monkeypatch, caplog):
    monkeypatch.setattr("src.tools.PERSIST_TIMEOUT_SECONDS", 0.01)
    tool = RunInSandboxTool(orch=FakeOrch(), user_id="u1", call_budget=8, trace_store=FakeStore(delay=5))
    assert (await tool.run(language="python", code="x"))["exit_code"] == 0
    assert "exec-1" in caplog.text
