"""Per-turn records and error tolerance for the sandbox and SC evals
(2026-12-11 model comparison). A GPT refusal and an "answered directly"
look identical in a score, so each turn's answer can be dumped; and one
model error (429, 400) must not abort a 100-turn run."""
import asyncio
import json
from types import SimpleNamespace as NS

import eval.eval_sandbox_invocation as SB
import eval.eval_sc as SC
from eval.harness import turn_record, write_jsonl


def _result(**kw):
    base = dict(message_text="hi", execution_ids=["e1"], sandbox_attempts=1, sc_tool_names=["sc_find_item"],
                hangar_edit_calls=[{"name": "hangar_fit"}], web_search_queries=2, sc_state="available")
    base.update(kw)
    return NS(**base)


def test_turn_record_shapes_a_result_and_an_error():
    rec = turn_record(eval_name="sandbox", model="openai/gpt-6.2-sol", case={"prompt": "p", "expect": "direct"},
                      result=_result())
    assert rec["answer"] == "hi" and rec["executions"] == 1 and rec["sc_tool_names"] == ["sc_find_item"]
    assert rec["hangar_edit_calls"] == ["hangar_fit"] and rec["error"] is None and rec["expect"] == "direct"
    err = turn_record(eval_name="sc", model="m", case={"prompt": "p"}, error="X: y")
    assert err["error"] == "X: y" and err["answer"] is None


def test_write_jsonl_appends(tmp_path):
    path = tmp_path / "out.jsonl"
    write_jsonl(str(path), [{"a": 1}])
    write_jsonl(str(path), [{"a": 2}])
    assert [json.loads(line)["a"] for line in path.read_text().splitlines()] == [1, 2]


class _Agent:
    def __init__(self, outcomes):
        self._outcomes = list(outcomes)

    async def process_chat(self, **kw):
        o = self._outcomes.pop(0)
        if isinstance(o, Exception):
            raise o
        return o


def test_sandbox_eval_skips_errored_turns(monkeypatch):
    outcomes = [_result(execution_ids=[]), RuntimeError("429"), _result()]
    agent = _Agent(outcomes)
    monkeypatch.setattr(SB, "EVAL_SET", [{"prompt": "a", "expect": "direct"}, {"prompt": "b", "expect": "sandbox"}])
    monkeypatch.setattr(SB, "_new_agent", lambda: agent)
    records, per_prompt, turns = asyncio.run(SB._run(runs=1))
    # second case: first attempt errored, so it has no record; third outcome unused
    assert records == [("direct", False)]
    assert [t["error"] for t in turns] == [None, "RuntimeError: 429"]
    assert per_prompt[1][1] is None  # no scored runs for that prompt


def test_sc_eval_skips_errored_turns(monkeypatch):
    agent = _Agent([_result(), RuntimeError("400 bad")])
    cfg = NS(sc_knowledge_url="u")

    async def no_preflight(*a, **k):
        return None
    monkeypatch.setattr(SC, "_build", lambda hangar_edits=True: (agent, None, cfg, None))
    monkeypatch.setattr(SC, "_preflight", no_preflight)
    monkeypatch.setattr(SC, "eval_cases", lambda hangar_edits=True: [{"prompt": "q", "expect_tool": "sc_find_item"}])
    records, turns = asyncio.run(SC._run(2, hangar_edits=False, with_turns=True))
    assert len(records) == 1
    assert [t["error"] for t in turns] == [None, "RuntimeError: 400 bad"]


def test_sc_eval_no_seed_skips_every_fixture_reset(monkeypatch):
    """--no-seed (2026-12-11): the eval members don't exist in the split-out
    hangar service, so the run measures tool selection and the write gates
    against 404s instead of resetting a fixture it cannot create."""
    agent = _Agent([_result(), _result()])
    cfg = NS(sc_knowledge_url="u")
    resets = []

    async def no_preflight(*a, **k):
        return None
    monkeypatch.setattr(SC, "_build", lambda hangar_edits=True: (agent, None, cfg, object()))
    monkeypatch.setattr(SC, "_preflight", no_preflight)
    monkeypatch.setattr(SC, "reset_hangar_fixture", lambda c: resets.append(c))
    monkeypatch.setattr(SC, "eval_cases", lambda hangar_edits=True: [
        {"prompt": "q", "expect_tool": "hangar_fit", "hangar_edit": True}])
    records, _ = asyncio.run(SC._run(2, hangar_edits=True, with_turns=True, seed=False))
    assert len(records) == 2 and resets == []
