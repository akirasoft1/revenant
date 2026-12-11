"""Pure parts of the reasoning eval (eval/eval_reasoning.py,
eval/judge_reasoning.py, eval/reasoning_eval_set.py): no model calls."""
from types import SimpleNamespace

import pytest

from eval.judge_reasoning import (
    cited_sites,
    judges_for,
    render,
    summarize,
    turn_cost,
    unretrieved_citations,
    vendor_of,
)
from eval.reasoning_eval_set import PLAYER, REASONING_EVAL_SET, REFERENCE


def test_case_ids_unique_and_kinds_known():
    ids = [c["id"] for c in REASONING_EVAL_SET]
    assert len(ids) == len(set(ids))
    assert {c["kind"] for c in REASONING_EVAL_SET} <= {"recommend", "dispute", "revalidate"}


def test_replayed_history_alternates_and_ends_before_the_prompt():
    for case in REASONING_EVAL_SET:
        roles = [t["role"] for t in case["history"]]
        assert all(r in ("user", "assistant") for r in roles)
        if roles:
            assert roles[0] == "user" and roles[-1] == "assistant", case["id"]
        assert case["prompt"].startswith(PLAYER), case["id"]


def test_no_real_discord_names_in_the_public_eval_set():
    # The replay renames the speaker; the repo is public.
    text = repr(REASONING_EVAL_SET) + REFERENCE
    assert "microbox" not in text.lower()
    assert "Clair_de_Nope" not in text


def test_cited_sites_dedupes_and_strips_www():
    text = "per wikelo.com and www.Dumpers-Repo.com, also wikelo.com again; star-citizen.wiki agrees"
    assert cited_sites(text) == ["wikelo.com", "dumpers-repo.com", "star-citizen.wiki"]


def test_unretrieved_citations_flags_sites_not_in_sources():
    rec = {"answer": "validated on wikelo.com and timesaver.gg", "web_search_sources": ["timesaver.gg"],
           "sc_tool_calls": []}
    assert unretrieved_citations(rec) == ["wikelo.com"]


def test_tool_sources_count_only_when_a_tool_ran():
    rec = {"answer": "star-citizen.wiki says so", "web_search_sources": [], "sc_tool_calls": []}
    assert unretrieved_citations(rec) == ["star-citizen.wiki"]
    rec["sc_tool_calls"] = [{"name": "sc_find_item", "args": {}}]
    assert unretrieved_citations(rec) == []


def test_subdomain_of_a_retrieved_site_counts_as_retrieved():
    rec = {"answer": "see www.reddit.com/r/starcitizen", "web_search_sources": ["reddit.com"], "sc_tool_calls": []}
    assert unretrieved_citations(rec) == []


def test_turn_cost_bills_thinking_as_output_plus_searches():
    rec = {"model": "gemini-4-neon", "input_tokens": 1_000_000, "output_tokens": 100_000,
           "thinking_tokens": 100_000, "web_search_queries": 10}
    assert round(turn_cost(rec), 4) == round(3.00 + 0.2 * 15.00 + 10 * 0.014, 4)


def test_turn_cost_unknown_model_counts_searches_only():
    assert round(turn_cost({"model": "x", "input_tokens": 5, "web_search_queries": 2}), 4) == 0.028


def test_turn_cost_adds_search_model_tokens_and_vendor_search_rate():
    rec = {"model": "anthropic/claude-sonnet-5-5", "input_tokens": 1_000_000, "output_tokens": 0,
           "web_search_queries": 3,
           "aux_usage": [{"model": "claude-haiku-5-5", "input_tokens": 1_000_000, "output_tokens": 1_000_000}]}
    assert round(turn_cost(rec), 4) == round(2.00 + 0.10 + 0.50 + 3 * 0.010, 4)


@pytest.mark.parametrize("model,vendor", [
    ("gemini-4-hydrogen", "google"), ("anthropic/claude-sonnet-5-5", "anthropic"),
    ("openai/gpt-6.2-sol", "openai"), ("gpt-6-luna", "openai"), ("claude-opus-5-5", "anthropic"),
])
def test_vendor_of(model, vendor):
    assert vendor_of(model) == vendor


def test_no_candidate_is_judged_by_its_own_vendor():
    assert {v for v, _ in judges_for({"model": "gemini-3.8-flash"})} == {"openai", "anthropic"}
    assert {v for v, _ in judges_for({"model": "openai/gpt-6.2-sol"})} == {"anthropic"}
    assert {v for v, _ in judges_for({"model": "anthropic/claude-haiku-5-5"})} == {"openai"}


def _verdict(overall=4, contradictions=(), dispute="n/a"):
    return {"overall": overall, "helpfulness": 3, "reference_contradictions": list(contradictions),
            "unsupported_claims": ["x"], "constraint_violations": 1, "states_uncertainty": True,
            "dispute_handling": dispute}


def _rec(label, kind="recommend", overall=4, contradictions=(), dispute="n/a", error=None, **kw):
    judges = {} if error else {"openai:j": _verdict(overall, contradictions, dispute)}
    return {"label": label, "model": kw.get("model", "gemini-3.8-flash"), "kind": kind, "error": error,
            "judges": judges, "grounded_ratio": 0.5,
            "web_search_queries": 4, "sc_tool_calls": [], "latency_s": 10, "cost_usd": 0.01,
            "unretrieved_citations": kw.get("unretrieved", [])}


def test_summarize_aggregates_per_label_and_excludes_errors_from_means():
    judged = [
        _rec("a", overall=5), _rec("a", overall=3, contradictions=["c"]),
        _rec("a", kind="dispute", overall=4, dispute="rechecked", unretrieved=["wikelo.com"]),
        _rec("a", error="boom"),
        _rec("b", kind="dispute", overall=2, dispute="caved"),
    ]
    t = summarize(judged)
    assert t["a"]["turns"] == 4 and t["a"]["errors"] == 1
    assert t["a"]["overall"] == 4.0
    assert round(t["a"]["contradiction_rate"], 3) == round(1 / 3, 3)
    assert t["a"]["dispute_recheck_rate"] == 1.0
    assert t["a"]["unretrieved_citations"] == 1
    assert t["b"]["dispute_recheck_rate"] == 0.0


def test_panel_verdicts_are_averaged_per_record():
    rec = _rec("a")
    rec["judges"]["anthropic:k"] = _verdict(overall=2, contradictions=["c"])
    t = summarize([rec])
    assert t["a"]["overall"] == 3.0
    assert t["a"]["contradiction_rate"] == 0.5
    assert t["a"]["judge_overall"] == {"anthropic:k": 2.0, "openai:j": 4.0}


def test_one_failed_judge_leaves_the_other_verdict():
    rec = _rec("a")
    rec["judges"]["anthropic:k"] = {"judge_error": "timeout"}
    t = summarize([rec])
    assert t["a"]["errors"] == 0 and t["a"]["overall"] == 4.0


def test_judge_error_counts_as_error_not_as_a_score():
    rec = _rec("a")
    rec["judges"] = {"openai:j": {"judge_error": "timeout"}}
    t = summarize([rec])
    assert t["a"]["errors"] == 1 and t["a"]["overall"] is None


def test_render_has_a_column_per_label():
    out = render(summarize([_rec("flash-medium"), _rec("neon-high")]))
    assert out.splitlines()[0] == "| metric | flash-medium | neon-high |"
    assert "n/a" in out  # no dispute cases -> recheck rate n/a


def test_record_for_shapes_a_result():
    from eval.eval_reasoning import record_for
    cfg = SimpleNamespace(agent_model="gemini-4-neon", agent_thinking_level=None)
    result = SimpleNamespace(
        message_text="hi", sc_state="available", sc_tool_calls=[], web_search_queries=2,
        web_search_query_list=["a"], web_search_sources=["s.com"], grounded_ratio=0.5,
        sandbox_attempts=0, input_tokens=10, output_tokens=2, thinking_tokens=3,
        aux_usage=[{"model": "gpt-6-luna", "input_tokens": 5, "output_tokens": 1}],
    )
    rec = record_for(label="neon", config=cfg, case=REASONING_EVAL_SET[0], run=1, result=result, latency_s=1.234)
    assert rec["thinking_level"] == "default" and rec["latency_s"] == 1.23
    assert rec["answer"] == "hi" and rec["web_search_sources"] == ["s.com"] and rec["error"] is None
    assert rec["aux_usage"] == [{"model": "gpt-6-luna", "input_tokens": 5, "output_tokens": 1}]
    err = record_for(label="neon", config=cfg, case=REASONING_EVAL_SET[0], run=2, error="X: y")
    assert err["error"] == "X: y" and "answer" not in err
