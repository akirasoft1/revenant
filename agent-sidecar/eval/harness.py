"""Offline eval harness for the sandbox-invocation decision.

Runs the real ChannelVoiceAgent (real prompt + model) against a fake
orchestrator so the tool-invocation *decision* is measured without spinning up
any pods.
"""
from dataclasses import dataclass

from src.orchestrator import OrchestratorResult


class FakeOrchestrator:
    """Stands in for SandboxOrchestrator. Records invocations and returns a
    canned success instantly so multi-call turns still terminate."""

    def __init__(self) -> None:
        self.calls = 0

    async def run(self, *, user_id, language, code, stdin, env):  # noqa: ANN001
        self.calls += 1
        return OrchestratorResult(
            execution_id=f"fake-{self.calls}",
            exit_code=0,
            stdout="(fake sandbox output)",
            stderr="",
            stdout_truncated=False,
            stderr_truncated=False,
            duration_ms=1,
            schedule_wait_ms=0,
            timed_out=False,
            oom_killed=False,
            orchestrator_error=None,
            egress_events=[],
            pod_name="fake",
            node_name=None,
        )


@dataclass
class ScoreCard:
    false_invocation_rate: float
    false_omission_rate: float
    n_direct: int
    n_sandbox: int


def score(records: list[tuple[str, bool]]) -> ScoreCard:
    """records: list of (expect, invoked). expect in {'direct', 'sandbox'}.

    false_invocation_rate = share of 'direct' prompts that fired the sandbox.
    false_omission_rate   = share of 'sandbox' prompts that did NOT fire it.
    """
    direct = [inv for exp, inv in records if exp == "direct"]
    sandbox = [inv for exp, inv in records if exp == "sandbox"]
    fi = (sum(direct) / len(direct)) if direct else 0.0
    fo = (sum(not inv for inv in sandbox) / len(sandbox)) if sandbox else 0.0
    return ScoreCard(
        false_invocation_rate=fi,
        false_omission_rate=fo,
        n_direct=len(direct),
        n_sandbox=len(sandbox),
    )


def turn_record(*, eval_name: str, model: str, case: dict, result=None, error: str | None = None) -> dict:
    """One JSON-able line per eval turn (`--out`): what the model said and
    which tools it used, so a refusal can be told apart from a direct answer."""
    rec = {
        "eval": eval_name, "model": model, "prompt": case.get("prompt"),
        "expect": case.get("expect", case.get("expect_tool")), "error": error, "answer": None,
    }
    if result is not None:
        rec.update({
            "answer": getattr(result, "message_text", None),
            "executions": len(getattr(result, "execution_ids", None) or []),
            "sandbox_attempts": getattr(result, "sandbox_attempts", 0),
            "sc_tool_names": list(getattr(result, "sc_tool_names", None) or []),
            "hangar_edit_calls": [c.get("name") for c in getattr(result, "hangar_edit_calls", None) or []],
            "web_search_queries": getattr(result, "web_search_queries", 0),
            "sc_state": getattr(result, "sc_state", None),
        })
    return rec


def write_jsonl(path: str, records: list[dict]) -> None:
    import json
    with open(path, "a") as fh:
        for rec in records:
            fh.write(json.dumps(rec) + "\n")
