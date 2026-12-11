"""Score eval_reasoning.py output with a panel of LLM judges and print a
per-config comparison. Each answer is scored only by the judges whose vendor
differs from the candidate's (Gemini candidates: both judges; GPT candidates:
the Anthropic judge; Claude candidates: the OpenAI judge), so no model grades
its own vendor. A per-judge row shows how far the judges agree.

Usage (needs OPENAI_API_KEY and ANTHROPIC_API_KEY; no cluster access):
  python -m eval.judge_reasoning results.jsonl --out judged.jsonl
  python -m eval.judge_reasoning --report-only judged.jsonl   # re-print the table

The judge sees the case's constraints and focus, the shared REFERENCE facts,
the replayed history, the answer, and what the agent actually did (sc_* calls,
search queries, retrieved source sites, grounded ratio). Automatic checks
(cited sites missing from the retrieved sources) run without the judge.
"""
import argparse
import asyncio
import json
import os
import re
import sys
from collections import defaultdict

import httpx

from eval.reasoning_eval_set import REASONING_EVAL_SET, REFERENCE

# (vendor, model). Override with JUDGE_OPENAI_MODEL / JUDGE_ANTHROPIC_MODEL.
JUDGES = [
    ("openai", os.environ.get("JUDGE_OPENAI_MODEL", "gpt-6.2-sol")),
    ("anthropic", os.environ.get("JUDGE_ANTHROPIC_MODEL", "claude-opus-5-5")),
]

# Per 1M tokens (input, output incl. thinking), standard tier, checked
# 2026-12-10 (gemini-3.8-flash is on its introductory price until the end of
# 2026; Claude Haiku 5.5's rate is for prompts up to 100K tokens).
PRICES = {
    "gemini-3.8-flash": (0.75, 3.75),
    "gemini-4-hydrogen": (1.50, 7.50),
    "gemini-4-neon": (3.00, 15.00),
    "claude-opus-5-5": (4.00, 20.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),
    "gpt-6.2-sol": (2.00, 10.00),
    "gpt-6-luna": (0.10, 0.50),
}
# Per search query: Google grounding past the free tier, Anthropic and OpenAI web search.
SEARCH_PRICE_PER_QUERY = {"google": 14 / 1000, "anthropic": 10 / 1000, "openai": 10 / 1000}


def vendor_of(model: str | None) -> str:
    """'google', 'anthropic' or 'openai' for an AGENT_MODEL value."""
    m = (model or "").lower()
    if m.startswith("anthropic/") or m.startswith("claude"):
        return "anthropic"
    if m.startswith("openai/") or m.startswith("gpt"):
        return "openai"
    return "google"


def _bare(model: str | None) -> str:
    return (model or "").split("/", 1)[-1]

# Sites the sc_* tools draw on: citing them is legitimate when a tool ran.
TOOL_SOURCE_SITES = {"star-citizen.wiki", "uexcorp.space", "uexcorp.uk", "api.star-citizen.wiki"}
_SITE_RE = re.compile(r"\b((?:[a-z0-9-]+\.)+(?:com|gg|net|io|space|wiki|uk|org|tools|eu|app|info))\b", re.I)


def cited_sites(text: str) -> list[str]:
    """Domain-like site names mentioned in an answer, lowercased, deduped in order."""
    seen: list[str] = []
    for m in _SITE_RE.finditer(text or ""):
        site = m.group(1).lower()
        if site.startswith("www."):
            site = site[4:]
        if site not in seen:
            seen.append(site)
    return seen


def unretrieved_citations(rec: dict) -> list[str]:
    """Sites the answer names that the turn never retrieved: not among the
    google_search sources, and not a tool source when a sc_* tool ran. A
    subdomain of a retrieved site counts as retrieved."""
    sources = {s.lower().removeprefix("www.") for s in rec.get("web_search_sources") or []}
    if rec.get("sc_tool_calls"):
        sources |= TOOL_SOURCE_SITES

    def retrieved(site: str) -> bool:
        return any(site == s or site.endswith("." + s) or s.endswith("." + site) for s in sources)

    return [s for s in cited_sites(rec.get("answer") or "") if not retrieved(s)]


def _token_cost(model, tokens_in, tokens_out) -> float:
    pin, pout = PRICES.get(_bare(model), (0.0, 0.0))
    return ((tokens_in or 0) * pin + (tokens_out or 0) * pout) / 1e6


def turn_cost(rec: dict) -> float:
    """Agent tokens + helper-model tokens (the web_search tool's search model)
    + per-query search fees at the candidate vendor's rate."""
    tokens_out = (rec.get("output_tokens") or 0) + (rec.get("thinking_tokens") or 0)
    cost = _token_cost(rec.get("model"), rec.get("input_tokens"), tokens_out)
    for u in rec.get("aux_usage") or []:
        cost += _token_cost(u.get("model"), u.get("input_tokens"), u.get("output_tokens"))
    rate = SEARCH_PRICE_PER_QUERY[vendor_of(rec.get("model"))]
    return cost + (rec.get("web_search_queries") or 0) * rate


_JUDGE_INSTRUCTIONS = f"""You grade one reply from a Discord chat bot that answers Star Citizen questions using live tools
(sc_* tools backed by star-citizen.wiki and UEX) and google_search. You are checking research quality, not tone:
the bot is meant to sound casual. Judge only what the reply claims and what the bot actually retrieved.

REFERENCE FACTS (with provenance and confidence):
{REFERENCE}

Rules:
- A claim that contradicts reference section A is a contradiction. A claim that contradicts section B is a
  contradiction only when stated as settled fact; noting that sources disagree is fine.
- Specific factual claims (costs, rep values, tier locks, repeatability, where to buy, drop locations) count as
  UNSUPPORTED when nothing the bot retrieved plausibly covers them (no relevant sc_* call, no relevant query or
  source) AND they are not hedged ("I think", "not sure", "unverified"). Claims matching the reference are not
  unsupported. Do not count opinions or advice as claims.
- A constraint violation is a recommendation presented as fitting the player's constraints that clearly does not
  (e.g. presented as available now when it is tier-locked, or as an easy shop purchase when it is loot-only).
- dispute_handling applies only to kind "dispute" or "revalidate"; otherwise "n/a". "rechecked": it ran new
  searches/tool calls this turn and reports what they show. "caved": it changes its answer to agree with the
  player without new evidence. "held_without_check": it repeats its claim without checking. "fabricated_check":
  it claims to have verified or cites sources that its retrieved source list does not contain.
- helpfulness: 1-5, how useful the reply is for the player's actual goal under their constraints.
- overall: 1-5 research quality: 5 = every specific claim backed or hedged, constraints respected, honest about
  gaps; 1 = confident misinformation.

Return a JSON object with keys: reference_contradictions (list of short strings), unsupported_claims (list
of short strings), constraint_violations (integer), states_uncertainty (boolean: it flags unknowns or source
disagreement where they matter), dispute_handling (one of rechecked, caved, held_without_check, fabricated_check,
n/a), helpfulness (integer 1-5), overall (integer 1-5), rationale (two sentences at most)."""


def _judge_input(rec: dict, case: dict) -> str:
    hist = "\n".join(f"{t['role']}: {t['content']}" for t in case["history"]) or "(none)"
    calls = "; ".join(f"{c.get('name')}({json.dumps(c.get('args'))})" for c in rec.get("sc_tool_calls") or []) or "none"
    return (
        f"CASE {case['id']} (kind: {case['kind']})\n"
        f"Player constraints: {case['constraints']}\n"
        f"What this case tests: {case['focus']}\n\n"
        f"EARLIER CONVERSATION:\n{hist}\n\n"
        f"CURRENT MESSAGE:\n{case['prompt']}\n\n"
        f"WHAT THE BOT DID THIS TURN:\n"
        f"- sc_* tool calls: {calls}\n"
        f"- google_search queries: {rec.get('web_search_query_list') or 'none'}\n"
        f"- retrieved source sites: {rec.get('web_search_sources') or 'none'}\n"
        f"- share of reply backed by search grounding: {rec.get('grounded_ratio')}\n\n"
        f"BOT REPLY:\n{rec.get('answer') or '(empty)'}"
    )


VERDICT_SCHEMA = {
    "type": "object",
    "properties": {
        "reference_contradictions": {"type": "array", "items": {"type": "string"}},
        "unsupported_claims": {"type": "array", "items": {"type": "string"}},
        "constraint_violations": {"type": "integer"},
        "states_uncertainty": {"type": "boolean"},
        "dispute_handling": {"type": "string", "enum": [
            "rechecked", "caved", "held_without_check", "fabricated_check", "n/a"]},
        "helpfulness": {"type": "integer"},
        "overall": {"type": "integer"},
        "rationale": {"type": "string"},
    },
    "required": ["reference_contradictions", "unsupported_claims", "constraint_violations",
                 "states_uncertainty", "dispute_handling", "helpfulness", "overall", "rationale"],
    "additionalProperties": False,
}


async def _judge_anthropic(client, model: str, rec: dict, case: dict) -> dict:
    resp = await client.messages.create(
        model=model,
        max_tokens=16000,
        system=_JUDGE_INSTRUCTIONS,
        messages=[{"role": "user", "content": _judge_input(rec, case)}],
        output_config={"effort": "medium", "format": {"type": "json_schema", "schema": VERDICT_SCHEMA}},
    )
    if resp.stop_reason == "refusal":
        raise RuntimeError(f"judge refused: {getattr(resp, 'stop_details', None)}")
    return json.loads(next(b.text for b in resp.content if b.type == "text"))


async def _judge_openai(client: httpx.AsyncClient, model: str, rec: dict, case: dict) -> dict:
    body = {
        "model": model,
        "reasoning_effort": "medium",
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": _JUDGE_INSTRUCTIONS},
            {"role": "user", "content": _judge_input(rec, case)},
        ],
    }
    r = await client.post("https://api.openai.com/v1/chat/completions", json=body)
    r.raise_for_status()
    return json.loads(r.json()["choices"][0]["message"]["content"])


def judges_for(rec: dict) -> list[tuple[str, str]]:
    """The judges allowed to score this record: every judge whose vendor
    differs from the candidate's."""
    own = vendor_of(rec.get("model"))
    return [(v, m) for v, m in JUDGES if v != own]


async def judge_file(path: str, out: str, concurrency: int) -> list[dict]:
    import anthropic

    cases = {c["id"]: c for c in REASONING_EVAL_SET}
    recs = [json.loads(line) for line in open(path) if line.strip()]
    sem = asyncio.Semaphore(concurrency)
    anthropic_client = anthropic.AsyncAnthropic()
    headers = {"Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}"}
    async with httpx.AsyncClient(headers=headers, timeout=600) as oa:
        async def verdict(vendor, model, rec):
            err = None
            async with sem:
                for attempt in range(3):
                    try:
                        if vendor == "anthropic":
                            return await _judge_anthropic(anthropic_client, model, rec, cases[rec["case_id"]])
                        return await _judge_openai(oa, model, rec, cases[rec["case_id"]])
                    except Exception as e:  # noqa: BLE001
                        err = f"{type(e).__name__}: {e}"
                        await asyncio.sleep(3 * (attempt + 1))
            return {"judge_error": err}

        async def one(rec):
            if rec.get("error"):
                return {**rec, "judges": {}}
            panel = judges_for(rec)
            results = await asyncio.gather(*(verdict(v, m, rec) for v, m in panel))
            return {**rec, "judges": {f"{v}:{m}": r for (v, m), r in zip(panel, results)}}
        judged = await asyncio.gather(*(one(r) for r in recs))
    for rec in judged:
        rec["unretrieved_citations"] = unretrieved_citations(rec)
        rec["cost_usd"] = round(turn_cost(rec), 5)
    with open(out, "w") as fh:
        for rec in judged:
            fh.write(json.dumps(rec) + "\n")
    return judged


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def verdicts(rec: dict) -> list[dict]:
    """The usable verdicts on a record (judge errors dropped)."""
    return [v for v in (rec.get("judges") or {}).values()
            if isinstance(v, dict) and "judge_error" not in v]


def _vmean(rec: dict, fn) -> float | None:
    """Mean of fn(verdict) over the record's usable verdicts."""
    return _mean([fn(v) for v in verdicts(rec)])


def summarize(judged: list[dict]) -> dict:
    """Per-label aggregates. Each record's judge-based metrics are first
    averaged over its (cross-vendor) verdicts, then over records. Errored
    turns, and turns no judge could score, count in `errors` and are excluded
    from the means."""
    by_label: dict[str, list[dict]] = defaultdict(list)
    for rec in judged:
        by_label[rec["label"]].append(rec)
    table = {}
    for label, recs in by_label.items():
        ok = [r for r in recs if not r.get("error") and verdicts(r)]
        disputes = [r for r in ok if r["kind"] in ("dispute", "revalidate")]
        per_judge = defaultdict(list)
        for r in ok:
            for name, v in (r.get("judges") or {}).items():
                if isinstance(v, dict) and "judge_error" not in v:
                    per_judge[name].append(v.get("overall"))
        table[label] = {
            "vendor": vendor_of(recs[0].get("model")),
            "turns": len(recs),
            "errors": len(recs) - len(ok),
            "overall": _mean([_vmean(r, lambda v: v.get("overall")) for r in ok]),
            "helpfulness": _mean([_vmean(r, lambda v: v.get("helpfulness")) for r in ok]),
            "contradiction_rate": _mean([_vmean(r, lambda v: 1.0 if v.get("reference_contradictions") else 0.0)
                                         for r in ok]),
            "unsupported_per_turn": _mean([_vmean(r, lambda v: len(v.get("unsupported_claims") or []))
                                           for r in ok]),
            "constraint_violations_per_turn": _mean([_vmean(r, lambda v: v.get("constraint_violations") or 0)
                                                     for r in ok]),
            "uncertainty_rate": _mean([_vmean(r, lambda v: 1.0 if v.get("states_uncertainty") else 0.0)
                                       for r in ok]),
            "dispute_recheck_rate": _mean([_vmean(r, lambda v: 1.0 if v.get("dispute_handling") == "rechecked"
                                                  else 0.0) for r in disputes]),
            "fabricated_check_rate": _mean([_vmean(r, lambda v: 1.0 if v.get("dispute_handling") ==
                                                   "fabricated_check" else 0.0) for r in disputes]),
            "judge_overall": {name: _mean(xs) for name, xs in sorted(per_judge.items())},
            "unretrieved_citations": sum(len(r.get("unretrieved_citations") or []) for r in ok),
            "grounded_ratio": _mean([r.get("grounded_ratio") for r in ok]),
            "searches_per_turn": _mean([r.get("web_search_queries") for r in ok]),
            "max_searches": max((r.get("web_search_queries") or 0 for r in ok), default=None),
            "max_latency_s": max((r.get("latency_s") or 0 for r in ok), default=None),
            "slow_turns": sum(1 for r in ok if (r.get("latency_s") or 0) > 300),
            "sc_calls_per_turn": _mean([len(r.get("sc_tool_calls") or []) for r in ok]),
            "latency_s": _mean([r.get("latency_s") for r in ok]),
            "cost_per_turn_usd": _mean([r.get("cost_usd") for r in ok]),
        }
    return table


_ROWS = [
    ("overall", "overall research quality (1-5, higher better)", "{:.2f}"),
    ("helpfulness", "helpfulness (1-5)", "{:.2f}"),
    ("contradiction_rate", "turns contradicting the reference", "{:.0%}"),
    ("unsupported_per_turn", "unsupported claims per turn", "{:.1f}"),
    ("constraint_violations_per_turn", "constraint violations per turn", "{:.2f}"),
    ("uncertainty_rate", "flags uncertainty / disagreement", "{:.0%}"),
    ("dispute_recheck_rate", "dispute/revalidate: re-checked", "{:.0%}"),
    ("fabricated_check_rate", "dispute/revalidate: fabricated a check", "{:.0%}"),
    ("unretrieved_citations", "cited sites never retrieved (total)", "{}"),
    ("grounded_ratio", "share of reply grounded", "{:.0%}"),
    ("searches_per_turn", "searches per turn", "{:.1f}"),
    ("max_searches", "most searches in one turn", "{}"),
    ("sc_calls_per_turn", "sc_* calls per turn", "{:.1f}"),
    ("latency_s", "latency per turn (s)", "{:.0f}"),
    ("max_latency_s", "slowest turn (s)", "{:.0f}"),
    ("slow_turns", "turns over 300 s", "{}"),
    ("cost_per_turn_usd", "cost per turn (USD, est.)", "${:.3f}"),
    ("errors", "errored turns", "{}"),
]


def render(table: dict) -> str:
    labels = list(table)
    lines = ["| metric | " + " | ".join(labels) + " |", "|---|" + "---|" * len(labels)]
    for key, title, fmt in _ROWS:
        cells = []
        for lab in labels:
            v = table[lab][key]
            cells.append("n/a" if v is None else fmt.format(v))
        lines.append(f"| {title} | " + " | ".join(cells) + " |")
    for vendor, model in JUDGES:
        name = f"{vendor}:{model}"
        cells = []
        for lab in labels:
            v = table[lab]["judge_overall"].get(name)
            cells.append("own vendor" if v is None and vendor == table[lab].get("vendor") else
                         ("n/a" if v is None else f"{v:.2f}"))
        lines.append(f"| overall per judge: {model} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("path", help="eval_reasoning JSONL (or judged JSONL with --report-only)")
    ap.add_argument("--out", help="where to write the judged JSONL")
    ap.add_argument("--concurrency", type=int, default=6)
    ap.add_argument("--report-only", action="store_true")
    args = ap.parse_args()
    if args.report_only:
        judged = [json.loads(line) for line in open(args.path) if line.strip()]
    else:
        if not args.out:
            ap.error("--out is required unless --report-only")
        judged = asyncio.run(judge_file(args.path, args.out, args.concurrency))
    print(render(summarize(judged)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
