"""Run the real channel-voice agent (real sc-knowledge MCP tools, real
google_search, FAKE sandbox) over the recommendation/research eval set and
write one JSON line per turn for eval/judge_reasoning.py to score.

The model and thinking level come from the environment, exactly as in
production (AGENT_MODEL, AGENT_THINKING_LEVEL), so one run = one candidate
configuration; --label names it in the output.

Usage (in-cluster, from a pod that can reach sc-knowledge; see eval/README.md):
  AGENT_MODEL=gemini-3.8-flash AGENT_THINKING_LEVEL=high \\
  python -m eval.eval_reasoning --label flash-high --runs 2 \\
      --system-prompt-file /tmp/channel_voice_prompt.txt --out /tmp/flash-high.jsonl
"""
import argparse
import asyncio
import json
import os
import sys
import time

os.environ.setdefault("MONGO_URI", "mongodb://unused/eval")
os.environ.setdefault("SANDBOX_BASE_IMAGE", "unused")
os.environ.setdefault("AGENT_MODEL", "gemini-3.8-flash")
os.environ.setdefault("SC_KNOWLEDGE_ENABLED", "true")
os.environ.setdefault("SC_KNOWLEDGE_URL", "http://sc-knowledge.discord-article-bot.svc.cluster.local:8080/mcp")
# Read-only eval: never attach the hangar write tools.
os.environ.pop("HANGAR_API_URL", None)

from src.agent import ChannelVoiceAgent  # noqa: E402
from src.config import load  # noqa: E402
from src.mcp_registry import build_mcp_toolsets  # noqa: E402
from src.sc_tools import ScToolsProvider, health_url_for  # noqa: E402
from eval.harness import FakeOrchestrator  # noqa: E402
from eval.reasoning_eval_set import REASONING_EVAL_SET  # noqa: E402

_BASE_PROMPT = "You are a helpful assistant in a private Discord channel."


def record_for(*, label, config, case, run, result=None, error=None, latency_s=0.0) -> dict:
    """One output line. `result` is an AgentChatResult (None on error)."""
    rec = {
        "label": label,
        "model": config.agent_model,
        "thinking_level": config.agent_thinking_level or "default",
        "case_id": case["id"],
        "kind": case["kind"],
        "run": run,
        "latency_s": round(latency_s, 2),
        "error": error,
    }
    if result is not None:
        rec.update({
            "answer": result.message_text,
            "sc_state": result.sc_state,
            "sc_tool_calls": result.sc_tool_calls,
            "web_search_queries": result.web_search_queries,
            "web_search_query_list": result.web_search_query_list,
            "web_search_sources": result.web_search_sources,
            "grounded_ratio": result.grounded_ratio,
            "sandbox_attempts": result.sandbox_attempts,
            "input_tokens": result.input_tokens,
            "output_tokens": result.output_tokens,
            "thinking_tokens": result.thinking_tokens,
            # helper models (the web_search tool's search model on non-Gemini agents)
            "aux_usage": list(getattr(result, "aux_usage", None) or []),
        })
    return rec


async def _run(args) -> int:
    config = load()
    toolsets = build_mcp_toolsets("channel_voice", config)
    sc_tools = ScToolsProvider(toolsets, health_url_for(config.sc_knowledge_url))
    if not sc_tools.enabled or not await sc_tools.available():
        print(f"eval_reasoning: PREFLIGHT FAILED -- sc-knowledge not reachable at {config.sc_knowledge_url}",
              file=sys.stderr)
        return 2
    agent = ChannelVoiceAgent(config=config, orchestrator=FakeOrchestrator(),
                              base_system_prompt=_BASE_PROMPT, sc_tools=sc_tools)
    system_prompt = open(args.system_prompt_file).read() if args.system_prompt_file else ""
    cases = [c for c in REASONING_EVAL_SET if not args.only or c["id"] in args.only]
    sem = asyncio.Semaphore(args.concurrency)
    lines: list[dict] = []

    async def one(case, run):
        async with sem:
            t0 = time.monotonic()
            try:
                result = await agent.process_chat(
                    user_id="eval", user_message=case["prompt"], system_prompt=system_prompt,
                    history=case["history"] or None,
                )
                rec = record_for(label=args.label, config=config, case=case, run=run,
                                 result=result, latency_s=time.monotonic() - t0)
            except Exception as e:  # noqa: BLE001 -- recorded, never fatal to the run
                rec = record_for(label=args.label, config=config, case=case, run=run,
                                 error=f"{type(e).__name__}: {e}", latency_s=time.monotonic() - t0)
            lines.append(rec)
            status = "ERR" if rec["error"] else f"q={rec.get('web_search_queries')} sc={len(rec.get('sc_tool_calls') or [])}"
            print(f"[{args.label}] {case['id']} run {run}: {rec['latency_s']}s {status}", flush=True)

    await asyncio.gather(*(one(c, r) for c in cases for r in range(1, args.runs + 1)))
    with open(args.out, "a") as fh:
        for rec in sorted(lines, key=lambda r: (r["case_id"], r["run"])):
            fh.write(json.dumps(rec) + "\n")
    errors = sum(1 for r in lines if r["error"])
    print(f"[{args.label}] wrote {len(lines)} records to {args.out} ({errors} errors)")
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", required=True, help="name of this candidate configuration")
    ap.add_argument("--runs", type=int, default=2)
    ap.add_argument("--concurrency", type=int, default=4)
    ap.add_argument("--system-prompt-file", help="the channel-voice system prompt to run under")
    ap.add_argument("--only", nargs="*", help="case ids to run (default: all)")
    ap.add_argument("--out", required=True, help="JSONL file to append to")
    sys.exit(asyncio.run(_run(ap.parse_args())))


if __name__ == "__main__":
    main()
