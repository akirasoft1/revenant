"""ADK tool wrapper around SandboxOrchestrator."""
import asyncio
import logging
import re
from dataclasses import asdict
from typing import Any

from .orchestrator import (
    SandboxOrchestrator,
    UserConcurrencyCap,
    GlobalConcurrencyCap,
)
from .trace_store import ExecutionRecord, TraceStore

log = logging.getLogger(__name__)

# The user is waiting on this turn, so a hung Mongo may delay it only this long.
PERSIST_TIMEOUT_SECONDS = 5.0

# Compiled regex, case-insensitive, matching Star Citizen data hosts that
# should be accessed via sc_* tools (or google_search) instead of the
# sandbox. The second group are the community sites the model was caught
# scraping through the sandbox for questions no sc_* tool covered.
# Blocking all of robertsspaceindustries.com (not just a few paths) is
# deliberate: the only reason to reach RSI from the sandbox here is scraping
# game data / patch notes, which google_search covers without a pod.
SC_DATA_HOST_PATTERN = re.compile(
    r"(uexcorp\.(space|uk)|star-citizen\.wiki|sc-trade\.tools|scunpacked"
    r"|starcitizen\.tools|erkul\.games|cstone\.space|sc-craft\.tools"
    r"|robertsspaceindustries\.com|spviewer\.eu|scmdb\.net)",
    re.IGNORECASE,
)


class ToolBudgetExceeded(Exception):
    pass


class RunInSandboxTool:
    """Stateful per-turn tool. One instance per agent turn so call_budget
    is scoped to a single user message."""

    def __init__(
        self, *, orch: SandboxOrchestrator, user_id: str, call_budget: int,
        trace_store: TraceStore | None = None, user_tag: str = "", channel_id: str = "",
        guild_id: str = "", interaction_id: str = "",
    ) -> None:
        self._trace_store = trace_store
        self._user_tag = user_tag
        self._channel_id = channel_id
        self._guild_id = guild_id
        self._interaction_id = interaction_id
        self._orch = orch
        self._user_id = user_id
        self._budget = call_budget
        self._used = 0
        self.attempts: int = 0
        self.execution_ids: list[str] = []
        self.results: list[Any] = []

    async def run(
        self,
        *,
        language: str,
        code: str,
        stdin: str | None = None,
        env: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        # Increment attempts FIRST, before any other check.
        self.attempts += 1

        # Check for SC host refusal BEFORE budget and orchestrator.
        # This refusal does NOT consume budget or append to execution_ids/results.
        m = SC_DATA_HOST_PATTERN.search(code or "") or SC_DATA_HOST_PATTERN.search(stdin or "")
        if m:
            log.info("run_in_sandbox refused: Star Citizen data host %s in code/stdin; "
                     "use sc_* tools or google_search", m.group(0))
            return {
                "exit_code": -4,
                "error": "use_sc_tools",
                "detail": "Star Citizen data is available through the sc_find_item, sc_compare_components, sc_faction_missions, sc_trade_routes, sc_commodity_prices, sc_location_shops and sc_org_guides tools; for anything they don't cover, use google_search if you have it. Do not fetch or scrape it in the sandbox.",
                "execution_id": None,
            }

        if self._used >= self._budget:
            raise ToolBudgetExceeded()
        turn_index = self._used
        self._used += 1
        try:
            result = await self._orch.run(
                user_id=self._user_id,
                language=language,
                code=code,
                stdin=stdin,
                env=env or {},
            )
        except UserConcurrencyCap:
            return {"exit_code": -2, "error": "user_concurrency_cap", "execution_id": None}
        except GlobalConcurrencyCap:
            return {"exit_code": -2, "error": "global_concurrency_cap", "execution_id": None}
        self.execution_ids.append(result.execution_id)
        self.results.append(result)
        await self._persist(result, turn_index=turn_index, language=language, code=code, stdin=stdin, env=env)
        return asdict(result)

    async def _persist(self, result, *, turn_index, language, code, stdin, env) -> None:
        """Save the run for reaction reveal and the bot's run records. Never
        fails the turn: the result is already in hand."""
        if self._trace_store is None:
            return
        try:
            rec = ExecutionRecord(
                **asdict(result),
                parent_interaction_id=self._interaction_id,
                user_id=self._user_id,
                user_tag=self._user_tag,
                channel_id=self._channel_id,
                guild_id=self._guild_id,
                agent_turn_index=turn_index,
                agent_rationale=None,
                language=language,
                code=code,
                stdin=stdin,
                env_keys=sorted(env or {}),
                runtime_events=[],
                resource_usage={},
            )
            await asyncio.wait_for(self._trace_store.record(rec), timeout=PERSIST_TIMEOUT_SECONDS)
        except Exception:  # noqa: BLE001
            log.error("failed to persist sandbox execution %s", result.execution_id, exc_info=True)
