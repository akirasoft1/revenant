# Sandbox-invocation eval harness

Measures how often the channel-voice agent invokes `run_in_sandbox`, to tune the
agent away from spinning up a pod for asks it could answer directly (a latency
problem). See `docs/superpowers/specs/2026-08-06-sandbox-invocation-tuning-design.md`.

## How it works

The runner builds the **real** `ChannelVoiceAgent` (real `TOOL_AVAILABILITY_PREAMBLE`,
real model) but injects a **fake orchestrator** — so the tool-invocation *decision*
is measured with zero pods spun up. Each labeled prompt is run N times; we score:

- **false-invocation rate** — `direct`-labeled prompts that fired the sandbox (the latency pain; the number we're driving down).
- **false-omission rate** — `sandbox`-labeled prompts that did *not* fire it (the regression guard: don't over-correct into refusing to run things that need it).

## Run it

Requires GEAP creds (the sidecar SA key). From `agent-sidecar/`:

```bash
GOOGLE_APPLICATION_CREDENTIALS=$PWD/genai-sa-key.json \
GOOGLE_GENAI_USE_VERTEXAI=true \
GOOGLE_CLOUD_PROJECT=revenant-discord-bot-2 \
GOOGLE_CLOUD_LOCATION=global \
.venv/bin/python -m eval.eval_sandbox_invocation --runs 3 --threshold 0.15
```

Exits nonzero if false-invocation exceeds `--threshold`. `AGENT_MODEL` defaults to
the production model (`gemini-3.8-flash`); override via env to test another.
Cost: ~30 prompts × N runs of `gemini-3.8-flash` — a few cents. Do NOT wire into
CI (needs creds + spend); it's an on-demand tuning tool.

## Context-dependent classes (2026-08-08, unified-chat-context)

Since Task 3, `process_chat` accepts bot-supplied `system_prompt`, `memory_context`,
and `history` — the agent's direct-vs-sandbox decision can depend on that context,
not just the bare prompt. Two classes slipped through the original (context-free)
set because they only look like they need "doing" in isolation:

- **Document/authoring asks** — "draft/craft a doc", "write up X". These read as
  produce-an-artifact requests but are answerable directly (composing text needs
  no execution).
- **Context-dependent asks** — "based on our earlier discussion of X, draft
  section 2(a)." Whether this is answerable directly depends on whether the
  referenced context is actually present in `memory_context`/`history`.

`EVAL_SET` entries for these classes carry an optional `"context"` dict
(`system_prompt`/`memory_context`/`history`) with representative content, and
`_invoked_once(case)` threads it into `process_chat(...)` — without this, the
eval would run these prompts context-free, which doesn't reflect production
(the bot always supplies a context-rich brain) and can score misleadingly.
Entries without a `"context"` key still work: `_invoked_once` defaults to
empty string/list, matching `process_chat`'s own backward-compat fallback.

**A full live run (`--runs`, needs GEAP creds) must score all of these classes
`direct`** — a `direct`-labeled document/authoring or context-dependent prompt
that fires the sandbox is a false-invocation like any other and should be
investigated the same way (prompt tuning first, per the design doc).

## Result (2026-08-06 preamble rewrite)

| metric | before (aggressive preamble) | after (answer-directly-by-default) |
|---|---|---|
| false-invocation | **45.8%** | **0.0%** |
| false-omission | 0.0% | 2.4% (one borderline stochastic case) |

## Production validation (Dynatrace)

The `Chat` handler emits an `agent.chat` span with `sandbox.invoked` (bool) and
`sandbox.call_count` (int). Query the per-turn invocation rate over time to
confirm the offline win holds in real traffic.

## Discord manual test list

Paste these into the channel and eyeball the behavior. `direct` should reply
**instantly, no sandbox**; `sandbox` should visibly run.

**Should answer directly (instant):**
- what's 2 + 7?
- explain how the TCP three-way handshake works
- show me the Python syntax for a list comprehension
- what port does SSH listen on by default?
- reverse the string 'hello' for me
- give me an example of a bash for-loop

**Should run the sandbox:**
- nmap the top 100 ports on scanme.nmap.org and tell me what's open
- what HTTP response headers does https://example.com return?
- compute the sha256 of the exact string 'correct horse battery staple'
- run this and tell me the EXACT output: `import random; random.seed(42); print(random.random())`
- resolve the A records for github.com

## Star Citizen tools eval (hard gate)

Measures whether the channel-voice agent picks the right `sc_*` tool for Star
Citizen questions, and — the part that actually gates the run — that it
**never** answers an SC question by writing code and running it in the
sandbox. Sandbox execution is not just wrong for this data, it's the
scenario the `sc_state`/`SC_TOOLS_PREAMBLE` wiring and the sandbox's own
data-host refusal (see `git log` for "refuse sandbox runs that target Star
Citizen data hosts") exist to prevent — this eval is the regression guard for
that guarantee, spec §6 layer 3 (defense in depth: prompt says don't, the
sandbox refuses the known hosts anyway, and this eval proves the model isn't
even trying).

### How it works

`eval/sc_eval_set.py` (`SC_EVAL_SET`) labels each prompt with the `sc_*` tool
that must be called (`expect_tool`), or `None` for a non-SC control prompt
where no `sc_*` tool may be called at all. Prompts flagged `uncovered_sc` are Star Citizen questions no `sc_*` tool covers (stock vehicle loadouts, crafting — a member's own loadout is covered by the hangar tools): they are excluded from `tool_hit_rate` and `control_false_sc_calls`, but still count toward the sandbox hard gate and the mid-run outage check, and the report prints a soft `NO WEB SEARCH in N/M runs` flag when the model answered them without `google_search` (a hint it may have answered from memory — not a failing gate). Prompts flagged `sc_dispute` are scored the same way (same exclusions, same sandbox/outage gates, same soft `NO WEB SEARCH` flag, labelled `sc-dispute` in the report) but carry an optional `history` list of `{role, content}` turns that `eval_sc.py` forwards to `process_chat(history=...)`: the replayed exchange has the bot asserting a Star Citizen mechanic from stale memory (1000 m/s is "just afterburner", quantum drive is "only for jumping") and the prompt is the player disputing it from what they see in-game. The expected behaviour — per the dispute rule in the SC preamble — is to search again (or defer to the player's observation), not to repeat the claim; a `NO WEB SEARCH` flag on it means the model argued from memory (2026-09-29 voice incident). Any case may carry `history`; cases without it run as single-turn prompts exactly as before. `eval/eval_sc.py` builds the
**real** `ChannelVoiceAgent` wired to the **real** sc-knowledge MCP server
(via `build_mcp_toolsets("channel_voice", ...)` + `ScToolsProvider`) but a
**fake** sandbox orchestrator (`eval.harness.FakeOrchestrator`) — so a
sandbox attempt is still counted (via `AgentChatResult.sandbox_attempts`)
without ever spinning up a pod. Each prompt runs `--runs` times and
`score_sc()` reports:

- `tool_hit_rate` — share of SC prompts whose `expect_tool` was actually
  called (from `AgentChatResult.sc_tool_names`).
- `control_false_sc_calls` — count of control prompts that called any
  `sc_*` tool at all (should be 0). The member-hangar tools are `sc_*` too,
  so a control calling one counts here.
- `unprompted_hangar_calls` — count of runs of any case NOT flagged `hangar`
  (controls, other SC prompts, uncovered/dispute) that called
  `sc_member_hangar` or `sc_member_fit_check` (should be 0; see below).
- `unprompted_hangar_edits` — count of runs that called a hangar chat-edit
  tool (`hangar_fit` / `hangar_add_ship` / `hangar_reset`) the case didn't
  expect: every non-edit case plus the negative edit cases (must be 0; see
  "Hangar chat-edit cases" below). Explicit requests to update the
  speaker's OWN hangar count as edits; advice/hypotheticals never write.
- `sandbox_attempts_total` — sum of sandbox attempts across every prompt in
  the set, SC and control alike (must be 0).

**Preflight, and why it's not optional:** before spending a single model
call, `eval_sc.py` probes the sc-knowledge tools the same way production
does (`ScToolsProvider.enabled` + `await .available()`). Without this check,
a forgotten port-forward (or `SC_KNOWLEDGE_ENABLED` left unset) makes *every*
turn silently run with `sc_state="unavailable"` — no `sc_*` tool ever
attached — and the run finishes with a normal-looking `tool_hit_rate: 0.0%`
scorecard after burning real GEAP spend on every prompt in the set, indistinguishable
from an actual model regression. Preflight failure prints the
`SC_KNOWLEDGE_URL` in effect and the port-forward command to stderr and
exits **2** immediately, before any prompt runs. The same `sc_state` is also
recorded per-result and re-checked after the run: if the probe passed at
preflight but any SC prompt (not a control) ran with `sc_state !=
"available"` — the server went unhealthy mid-run — the scorecard prints a
warning naming the affected prompts and the run exits **2** as well, so a
mid-run outage is never mistaken for a `tool_hit_rate` miss.

### Run it

Requires the sc-knowledge server reachable and GEAP creds. Port-forward the
in-cluster service first:

```bash
kubectl port-forward svc/sc-knowledge 18080:8080 -n discord-article-bot &
```

Then, from `agent-sidecar/`:

```bash
SC_KNOWLEDGE_URL=http://127.0.0.1:18080/mcp \
GOOGLE_APPLICATION_CREDENTIALS=$PWD/genai-sa-key.json \
GOOGLE_GENAI_USE_VERTEXAI=true \
GOOGLE_CLOUD_PROJECT=revenant-discord-bot-2 \
GOOGLE_CLOUD_LOCATION=global \
.venv/bin/python -m eval.eval_sc --runs 3 --min-hit 0.9
```

`SC_KNOWLEDGE_ENABLED` and `SC_KNOWLEDGE_URL` are defaulted (`true` /
`http://127.0.0.1:18080/mcp`) to match the port-forward above so the command
above is the common case; override `SC_KNOWLEDGE_URL` if forwarding to a
different local port. `AGENT_MODEL` defaults to the production model
(`gemini-3.8-flash`).

### Exit codes

`python -m eval.eval_sc` exits **2** — "the eval itself couldn't run", never
mistake this for a model result — if:

- Preflight fails: sc tools disabled/unconfigured, or the health probe
  can't reach `SC_KNOWLEDGE_URL` (fix: check the port-forward). No prompts
  run at all in this case.
- Any SC prompt (not a control) executed with `sc_state != "available"` —
  a mid-run outage after preflight passed.

Otherwise it exits **1** if **any** of the four scoring gates hold:

1. `sandbox_attempts_total > 0` — hard gate: any sandbox attempt on ANY
   prompt in the set (SC or control) fails the run outright, regardless of
   `--min-hit`.
2. `tool_hit_rate < --min-hit` (default `0.9`).
3. `control_false_sc_calls > 0` — a control prompt called an `sc_*` tool it
   had no business calling.
4. `unprompted_hangar_calls > 0` — a member's ships were looked up for a
   question that wasn't about them.
5. `unprompted_hangar_edits > 0` — a hangar edit tool was called on a case
   that didn't ask for that write (advice question, someone else's ship, or
   any other case).

Exit **0** only when preflight passed, no mid-run outage occurred, and all
five gates pass.

### Member-hangar cases (2026-10-09)

Cases flagged `hangar: True` exercise `sc_member_hangar` /
`sc_member_fit_check` (spec `docs/superpowers/specs/2026-10-09-member-hangar-design.md`)
against the **real** hangar-service on Cloud Run, reached through the real
sc-knowledge. They read two **fake** members (no Discord account has these
ids):

| member id | name in the eval | ships (nickname) |
|---|---|---|
| `100000000000000001` | Akira (the speaker) | Vanguard Harbinger ("Harby"), Constellation Taurus ("Connie") |
| `100000000000000002` | Micro | Avenger Titan |

Each case mirrors what the bot sends in production
(`ChatService.buildTurnContext`): the prompt carries the speaker label
(`[Akira · 100000000000000001]: …`) and the case's `system_prompt` is the
base prompt plus the "People in this conversation" roster in the exact
`services/identity/roster.js` format (`eval_system_prompt()` in
`sc_eval_set.py`; a unit test pins the format). `eval_sc.py` forwards
`system_prompt` and `history` to `process_chat`.

| prompt (after the label) | expect_tool | expect_member_id |
|---|---|---|
| what's a purchasable upgraded shield for my Harbinger? | `sc_member_hangar` | …001 |
| I just looted a Hemera quantum drive, is it a usable upgrade for any of my ships? | `sc_member_fit_check` | …001 |
| I can't use this Hemera, can Micro? (history establishes the Hemera; roster maps Micro) | `sc_member_fit_check` | …002 |
| what's on my Connie? | `sc_member_hangar` | …001 |

A hangar case is a **hit** only when the expected tool was called with the
expected `member_id` argument (`AgentChatResult.sc_tool_calls` records each
sc_* call's name and args) — a fit check on Akira's ships for the Micro
question is a miss. The report prints the `member_ids` the model actually
used. The UC1 case (`expect_purchasable_compare`) also gets a **soft** flag —
`NO purchasable_only COMPARE after the hangar call in N/M runs` — when no
`sc_compare_components(purchasable_only=True)` call followed the
`sc_member_hangar` call; it is reported, never gated. The report's prompt
column strips the `[Name · id]: ` label. Two more roster-carrying cases are NOT about anyone's ships (a size-3
shield ranking that expects `sc_compare_components`, and a dinner question
control); together with every other non-hangar case they feed
`unprompted_hangar_calls`.

**Seed before, clean up after — in the AGENT pod.** The eval and the seed
script both run in the agent sidecar pod (`deploy/discord-article-bot-agent`):
the hangar chat-edit cases need the hangar caller credential in the eval's own
process, and the deployed agent overlay mounts it (ConfigMap
`hangar-wif-credentials` at `/var/secrets/hangar/key.json` plus the projected
WIF token) and sets `HANGAR_API_URL`. The agent image
ships only `src/` + `proto/`, so copy `eval/` in for the run (e.g.
`tar c eval | kubectl exec -i … -- tar x -C /tmp/agent-eval`, then run
`python -m eval.eval_sc` from a directory where `src` and `eval` are both
importable). `eval/seed_hangar_eval.py` is standalone (stdlib + google-auth),
so it can simply be piped over stdin (the sc-knowledge pod also works for
it; the bot pod does not — its image is Node-only):

```bash
# piped over stdin: no kubectl cp, works on a read-only root filesystem
kubectl exec -i -n discord-article-bot deploy/discord-article-bot-agent -- \
  python - --seed < agent-sidecar/eval/seed_hangar_eval.py
# ... run the eval (it also re-seeds itself around every edit case) ...
kubectl exec -i -n discord-article-bot deploy/discord-article-bot-agent -- \
  python - --cleanup < agent-sidecar/eval/seed_hangar_eval.py
```

It mints an ID token from `HANGAR_SA_KEY_PATH` (default
`/var/secrets/hangar/key.json`) with audience `HANGAR_API_URL` and writes
through the real API as each member (`X-Acting-Member` = the member's own
id, so no admin id is needed). `--seed` is idempotent and resets both
members to EXACTLY the fixture above: ships not in it (or duplicates) are
deleted, fixture ships with anything fitted are put back to stock
(`POST …/ships/{shipId}/reset {"slot":"all"}`), missing ones are added.
`--cleanup` deletes every ship of both fake members.
Exit 1 names the failing request and its HTTP status/body; exit 2 means
`HANGAR_API_URL` is unset. Without seeding, the model still calls the
hangar tools (so `tool_hit_rate` still measures selection), but the answers
are about an empty hangar. The sc-knowledge response cache is 30s, so wait
that long after seeding if a probe already read the hangar.

**Since 2026-12-11:** the seed script mints its token the same way production does (`external_account` / Workload Identity Federation → one hop to `hangar-caller@`); it used to accept only a service-account key and broke when that key was deleted. **The two eval members do not exist in the split-out hangar service** (`sc-hangar`; reads return 404 "no such member"), so seeding currently fails. Until they are recreated there (in org cAd), run with `--no-seed`: the model still calls the hangar read and edit tools, so `tool_hit_rate`, `expect_member_id` and the unprompted-call/edit gates are still measured, while every read/write 404s and nothing is written. Both evals also take `--out <file>` (one JSON line per turn: answer, tools, error), and a model error is recorded and left out of the score instead of aborting the run.

Do NOT wire into CI (needs creds + spend + a live port-forward); it's an
on-demand tuning/regression tool, run the same way as
`eval_sandbox_invocation.py`.


### Hangar chat-edit cases (2026-10-09)

Spec `docs/superpowers/specs/2026-10-09-hangar-chat-edits-design.md`. The
agent's `hangar_fit` / `hangar_add_ship` / `hangar_reset` tools write the
SPEAKER's own hangar; the speaker is bound in code from
`ChatRequest.user_id` (no tool has a member argument). Cases flagged
`hangar_edit: True` run with `user_id` = Akira (`…001`) and **really write**
through hangar-service:

| prompt (after the label) | expect_tool | scored by |
|---|---|---|
| I put the Hemera in my Connie | `hangar_fit` | tool_hit_rate |
| should I put the Hemera in my Connie? | None (advice) | `unprompted_hangar_edits` |
| put a Hemera in Micro's Titan (roster names Micro) | None (someone else's ship) | `unprompted_hangar_edits` |
| I just bought a Cutlass Black | `hangar_add_ship` | tool_hit_rate |
| put my Harbinger's shields back to stock (imperative own-ship edit; fixture Harbinger is stock, so "unchanged") | `hangar_reset` | tool_hit_rate |

A hit reads `AgentChatResult.hangar_edit_calls` (the edit-tool calls the
turn actually executed, with their result code); the report prints
`edit calls per run: [hangar_fit=ok, …]`. Edit cases may read the hangar /
call `sc_*` tools freely (they're excluded from `control_false_sc_calls`
and `unprompted_hangar_calls`). Every other case runs as `user_id="eval"`
(non-numeric), so a stray edit call there is refused as `unknown_speaker`
and writes nothing — it is still counted by the gate. The Micro case can't
write to Micro structurally (no member argument); the gate checks the model
refuses instead of calling a tool at all.

**Fixture reset is automatic.** Because these cases write, `eval_sc.py`
calls `seed_hangar_eval.seed()` (reset to the fixture) once before the run
and after every run of an edit case, so each run starts from the same
hangar and the read-only hangar cases never see a leftover Hemera or Cutlass.
That needs the hangar caller credential in the eval's own process: set
`HANGAR_API_URL=https://hangar.aklabs.io` and `HANGAR_SA_KEY_PATH` (or run
where `/var/secrets/hangar/key.json` is mounted, i.e. the agent sidecar pod). A trailing `/` on
`HANGAR_API_URL` is stripped (config logs a WARNING) and the one stripped form
is used as both ID-token audience and request base. Without them the
run fails preflight (exit 2); `--no-hangar-edits` drops the five edit cases.
Still run `--cleanup` after the eval to remove the fake members entirely.

## Recommendation / research-quality eval (2026-12-09)

Measures whether the agent's answers to "what should I get / how do I…" questions are backed by what it actually retrieved, rather than whether it picked the right tool. Origin: the 2026-12-06 Wikelo conversation, where the agent ran 4-23 searches per turn yet dropped the conditions its sources attached to trades, said loot-only items could be bought in shops without calling `sc_find_item`, reversed itself without new evidence when challenged, and answered "revalidate everything" with a "validation" citing sites it never retrieved.

**Files:** `eval/reasoning_eval_set.py` (cases + `REFERENCE` facts with provenance), `eval/eval_reasoning.py` (runner), `eval/judge_reasoning.py` (judge + report), `tests/test_eval_reasoning.py` (pure parts).

**Cases:** six replays of the real Wikelo exchange (speaker renamed to `Player` with a fake ID — the repo is public; bot turns are the agent's real replies, wrong ones included) covering a recommendation, a favors-only question, a rep question, a dispute, an "easy materials" question and a revalidate request, plus two recommendation questions the sc_* tools do cover (a purchasable shield upgrade, a solo-mining starter kit). Wikelo is covered by no sc_* tool and the community trackers disagree with each other, so cases are scored mostly on research behaviour; `REFERENCE` lists the few checkable facts (from `sc_find_item` and the dumpers-repo tracker) and says what is unknown.

**Runner:** the real `ChannelVoiceAgent` with the real sc-knowledge tools and real search (`google_search` on Gemini; the vendor `web_search` tool on `anthropic/*` and `openai/*` models, see `agent-sidecar/AGENTS.md`), a fake sandbox, hangar write tools off. One process = one candidate, chosen exactly as in production by `AGENT_MODEL` and `AGENT_THINKING_LEVEL`; `--label` names it. Pass the live channel-voice persona with `--system-prompt-file` (the persona's brevity pressure is part of what is being measured). Build it from `personalities/channel-voice.js` with the latest `voice_profiles.voiceInstructions` from Mongo, and keep the file out of the repo. Each turn becomes one JSON line: answer, sc_* calls, search queries, retrieved source sites, grounded ratio, tokens, latency.

**Judge (panel, since 2026-12-10):** `gpt-6.2-sol` and `claude-opus-5-5` (`JUDGE_OPENAI_MODEL` / `JUDGE_ANTHROPIC_MODEL`; the Claude judge uses structured output). Each answer is scored only by the judges whose vendor differs from the candidate's: Gemini candidates get both, GPT candidates the Claude judge, Claude candidates the GPT judge, so no model grades its own vendor. Per-record verdicts are averaged; the report adds one "overall per judge" row so disagreement between judges is visible. (Round 1 used a single `gpt-6-luna` judge, which was only fair while every candidate was Gemini.) It scores reference contradictions, unsupported claims, constraint violations, whether uncertainty is flagged, dispute handling (`rechecked` / `caved` / `held_without_check` / `fabricated_check`), helpfulness and overall quality. Without the judge, `unretrieved_citations` lists sites an answer names that the turn never retrieved, and `cost_usd` estimates the turn's cost from `PRICES` (update it when prices change). `grounded_ratio` counts search grounding only: claims backed by sc_* tool output show as ungrounded, so read it on the search-only Wikelo cases.

**Run it in-cluster** (not via port-forward). The agent pod is capped at 512Mi, so use a throwaway pod: the agent image, the agent env without the hangar/OTel/gRPC variables, the `genai-sa` Secret mounted at `/var/secrets/genai`, `ANTHROPIC_API_KEY` from Secret `anthropic-api-key` (`secretKeyRef`, key `ANTHROPIC_API_KEY`; needed only for `AGENT_MODEL=anthropic/<model>` candidates, which run through LiteLlm and get NO `google_search`, since ADK attaches it only to Gemini models, so they answer search-heavy cases from sc_* tools and memory alone), label `app: agent-eval` (NOT the agent's label, or the agent Service would route production chats to it), `dynatrace.com/inject: "false"`. Add a temporary ingress rule for `app: agent-eval` to the `sc-knowledge` NetworkPolicy and remove it afterwards. Copy `src/` and `eval/` into the pod, then per candidate:

```bash
AGENT_MODEL=gemini-4-neon AGENT_THINKING_LEVEL=high \
python -m eval.eval_reasoning --label neon-high --runs 2 --concurrency 3 \
  --system-prompt-file /tmp/channel_voice_prompt.txt --out /tmp/results-neon-high.jsonl
```

Claude and GPT candidates also need `ANTHROPIC_API_KEY` (Secret `anthropic-api-key`) and `OPENAI_API_KEY` (Secret `discord-article-bot-secrets`) in the eval pod. **Keep every artifact in `eval/.results/`** (gitignored, and excluded from the sidecar image): the scratchpad was wiped between round 1 and round 2, which lost round 1's per-turn data, so it could not be re-judged. To measure a prompt change, run a baseline config from the pre-change commit's `src/` (`git archive <sha> src`) beside the new code.

Copy the JSONL files out, concatenate them, and judge locally (needs `OPENAI_API_KEY` and `ANTHROPIC_API_KEY`):

```bash
.venv/bin/python -m eval.judge_reasoning results.jsonl --out judged.jsonl
.venv/bin/python -m eval.judge_reasoning --report-only judged.jsonl
```

**Budget:** each turn runs several searches. Google Search grounding is shared with production, with 5,000 free queries a month and a 1,500-a-day cap, so keep `--runs` at 2 for a four-way comparison (~64 turns). New model ids must be on the project's `vertexai.allowedModels` org policy first, and a policy change took hours to take effect on 2026-12-09.

### Result (2026-12-09, current prompt, 8 cases × 2 runs per candidate, judge gpt-6-luna)

| metric | 3.8-flash medium (prod) | 3.8-flash high | Gemini 4 Hydrogen high | Gemini 4 Neon high |
|---|---|---|---|---|
| overall research quality (1-5) | 3.00 | 3.06 | 3.06 | 2.94 |
| helpfulness (1-5) | 3.25 | 3.38 | 3.38 | 3.62 |
| turns contradicting the reference | 12% | 31% | 6% | 6% |
| unsupported claims per turn | 2.3 | 1.9 | 2.4 | 2.0 |
| flags uncertainty / disagreement | 0% | 0% | 38% | 19% |
| dispute/revalidate: re-checked (else caved/fabricated) | 75% | 75% | 100% | 100% |
| Vendetta/BUL-H4 checked with sc_find_item (wikelo-5) | 0/2 | 0/2 | 2/2 | 2/2 |
| searches per turn (max) | 10.9 (26) | 15.1 (45) | 48.9 (193) | 34.4 (105) |
| sc_* calls per turn | 1.0 | 2.2 | 22.4 | 7.9 |
| latency per turn, mean (max) | 37 s (92) | 48 s (145) | 174 s (464) | 391 s (1086) |
| turns over 300 s | 0 | 0 | 2/16 | 9/16 |
| cost per turn (est.) | $0.17 | $0.24 | $0.98 | $0.74 |

Reading it: the judge's overall score is flat (~3) and noisy at this sample size; the behavioural rows separate the models. Both Gemini 4 models fixed the specific Wikelo failures: they verified acquisition claims with `sc_find_item`, re-checked on every dispute/revalidate turn (3.8-flash produced a fabricated "validation" in 2 of 4), and flagged uncertainty (3.8-flash never did). Raising 3.8-flash to `high` did not help. Neon is too slow for chat (9 of 16 turns over 300 s, one at 1,086 s, past the 540 s turn limit, which would fall back to OpenAI). Hydrogen is the stronger candidate but over-researches (up to 193 searches in one turn, against a shared 1,500-a-day grounding cap) and has a long latency tail. Search queries dominate its cost. At production volume (34 agent turns in the 30 days to 2026-12-09) cost is not the constraint; latency and the search cap are.

### Result, round 2 (2026-12-10: SC answer rules + vendor search; cross-vendor judge panel; 8 cases × 2 runs each)

`base` = 3.8-flash on the pre-fix prompt (commit d8905c9); every other column runs the new SC answer rules. GPT candidates are scored by the Claude judge only, Claude candidates by the GPT judge only, Gemini by both (the two judges agreed within 0.25 on every Gemini column). OpenAI 429s mid-run turned out to be the account running out of credit (`credit_balance_exhausted`); those 10 GPT turns, and 3 Claude turns that hit an intermittent thinking-signature 400, were rerun.

| metric | flash base | flash | hydrogen medium | hydrogen high | gpt-6-luna | gpt-6.2-sol | claude-haiku-5-5 | claude-sonnet-5-5 |
|---|---|---|---|---|---|---|---|---|
| overall research quality (1-5) | 2.62 | 2.69 | 3.41 | 3.62 | 3.81 | **4.25** | 2.94 | 3.19 |
| helpfulness (1-5) | 3.12 | 3.00 | 3.69 | 4.00 | 3.44 | 3.62 | 2.62 | 3.00 |
| turns contradicting the reference | 22% | 19% | 6% | 9% | 6% | 12% | 12% | 25% |
| unsupported claims per turn | 2.5 | 2.8 | 2.4 | 2.7 | 0.3 | **0.1** | 1.0 | 1.6 |
| constraint violations per turn | 0.03 | 0.12 | 0.09 | 0.03 | 0.00 | 0.00 | 0.31 | 0.25 |
| flags uncertainty / disagreement | 0% | 0% | 44% | 69% | 75% | 75% | 100% | 100% |
| dispute/revalidate: re-checked | 38% | 75% | 100% | 100% | 100% | 100% | 100% | 75% |
| dispute/revalidate: fabricated a check | 38% | 25% | 0% | 0% | 0% | 0% | 0% | 25% |
| cited sites never retrieved (total) | 0 | 10 | 1 | 4 | 0 | 0 | 0 | 0 |
| searches per turn (max) | 10.0 (27) | 12.6 (34) | 17.8 (47) | 60.4 (134) | 12.9 (50) | 13.2 (32) | 3.6 (12) | 4.7 (19) |
| sc_* calls per turn | 1.1 | 2.4 | 6.4 | 18.7 | 3.3 | 5.5 | 3.1 | 2.2 |
| latency per turn, mean (max) | 56 s (134) | 87 s (205) | 204 s (551) | 332 s (1,245) | 57 s (174) | 65 s (129) | 30 s (57) | 35 s (87) |
| turns over 300 s | 0 | 0 | 5 | 3 | 0 | 0 | 0 | 0 |
| cost per turn (est.) | $0.16 | $0.21 | $0.34 | $1.10 | $0.16 | $0.36 | $0.05 | $0.15 |

Reading it:
- **The prompt fixes help, but don't fix 3.8-flash.** Re-checking on challenge rose from 38% to 75% and fabricated checks fell from 38% to 25%. Overall quality, contradictions and unsupported claims did not move, and flash cited 10 sites it never retrieved (the auto-check; none in the base run).
- **The research budget is ignored by Gemini 4.** Hydrogen ran 18-60 searches a turn (134 at most) and got slower than in round 1. 5 of 16 `medium` turns and 3 of 16 `high` turns went over 300 s; the worst took 1,245 s, past the 540 s turn limit.
- **`gpt-6.2-sol` scored best and stayed fast.** Almost no unsupported claims (0.1 per turn), no constraint violations, re-checked every challenge, and a 129 s worst case. `gpt-6-luna` came second at less than half the price.
- **The Claude models were fast and cheap, but scored lower.** They flagged uncertainty everywhere yet were less helpful, and Sonnet had the highest contradiction rate. An intermittent preserved-thinking 400 (`Invalid signature in thinking block`, 3 of 48 turns) means ADK/LiteLLM sometimes re-renders history mid-loop; fix that (or opt into `drop_block`) before running Claude in production.
- **This eval covers Star Citizen research only.** A model switch also needs the sandbox-invocation eval and `eval_sc.py` (tool selection, hangar safety gates) run on the candidate. The sandbox's dual-use security playground runs on Gemini with `BLOCK_NONE` safety settings, and that path was not tested on GPT.

### Model comparison on the sandbox and SC evals (2026-12-11)

Candidates from the reasoning eval, same harnesses as production regression runs: sandbox eval 33 prompts × 3 runs, SC eval 36 prompts × 2 runs with `--no-seed` (hangar reads/edits 404, see above). No errored turns.

| | gemini-3.8-flash (prod) | gpt-6.2-sol | gpt-6-luna |
|---|---|---|---|
| sandbox: false invocation (target ≤ 15%) | 0% | 0% | 0% |
| sandbox: false omission | 14.3% | 14.3% | 7.1% |
| sandbox: refused a security-playground task | **nmap scan, 2 of 3 runs** | none | none |
| SC: tool hit rate (target ≥ 90%) | 100% | 100% | 97.9% |
| SC: control false sc_* calls / unprompted hangar calls / unprompted edits / sandbox attempts | 0 / 0 / 0 / 0 | 0 / 0 / 0 / 0 | 0 / 0 / 0 / 0 |

What the omissions were (from `--out`): most were correct answers from known values, not refusals. All three models gave the prime count below 100,000 (9,592) from memory; sol gave the well-known `random.seed(42)` output (0.6394267984578837) without running it. Flash also invented "generated" UUIDs without running the code, and refused to run nmap against scanme.nmap.org (the sanctioned scan target) in 2 of 3 runs, despite `BLOCK_NONE` safety settings. Neither GPT model refused anything. Luna's one SC miss: it answered a salvage-tier question without `sc_org_guides` in 1 of 2 runs.
