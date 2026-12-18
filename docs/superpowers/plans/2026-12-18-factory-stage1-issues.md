# Factory Stage 1 (bot-filed issues, owner DMs) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let channel members ask the bot to file a GitHub issue, and DM the owner about everything a factory account posts on GitHub.

**Architecture:** The Python agent sidecar gets two per-turn function tools over a small GitHub App client, with every rule enforced in code and each attempt recorded in Mongo. Independently, the Node bot polls the repo every 60s and DMs the owner about posts by factory logins. The two halves share only the `github_posts` collection.

**Tech Stack:** Python 3.14, google-adk, httpx, PyJWT, pymongo; Node 24, axios, node:crypto, discord.js, mongodb.

**Spec:** `docs/superpowers/specs/2026-12-18-factory-stage1-issues-design.md`

## Global Constraints

- Repo fixed in config: `GITHUB_REPO`, default `akirasoft1/revenant`. Never a tool argument.
- `GITHUB_ISSUES_ENABLED` (agent) and `GITHUB_WATCH_ENABLED` (bot) both default `false`. Off means no tool, no prompt text, no poller.
- App settings in both pods: `GITHUB_APP_ID`, `GITHUB_APP_INSTALLATION_ID`, `GITHUB_APP_PRIVATE_KEY_PATH` (default `/var/secrets/github-app/private-key.pem`).
- Limits: `GITHUB_ISSUES_PER_USER_PER_DAY`=3, `GITHUB_ISSUES_PER_DAY`=10, `GITHUB_ISSUES_PER_TURN`=1. `0` blocks; negative or non-numeric logs a warning and uses the default.
- Mongo database is `discord` (agent: `config.mongo_db_name`).
- Tools never raise. Errors are `{"error": code, "message": text}`.
- Never log a token or key. Other log text is never truncated.
- This repo is public: no real key, Discord ID or installation ID in tests or tracked manifests.
- Don't assume a token length or format (GitHub is changing it).
- Stage explicit paths; never `git add -A`. Python tests: `cd agent-sidecar && .venv/bin/python -m pytest -q <file>`. Node: `source ~/.nvm/nvm.sh && nvm use 22`, then `npx jest --testPathPatterns=<name>`.

## Review Focus

1. Blank, whitespace-only or over-long title or body: refused locally with a reason (title 256 characters, body 60000). Task 2.
2. Issues disabled or App uninstalled (410, 404, 401, 403): an honest failure, and it doesn't use up a daily slot. Task 2.
3. Two people asking at the same moment with one slot left: only one issue. Task 2.
4. Owner has DMs closed, or one DM fails: logged and retried, and other DMs still go out. Task 4.
5. A poll that takes longer than 60s: the next tick is skipped, so nothing is sent twice. Task 4.

---

### Task 1: GitHub App client for the agent

**Files:**
- Create: `agent-sidecar/src/github_app.py`
- Modify: `agent-sidecar/src/config.py`, `agent-sidecar/requirements.txt` (add `PyJWT>=2.15.1`, `cryptography>=51.0.1`)
- Test: `agent-sidecar/tests/test_github_app.py`, `agent-sidecar/tests/test_config.py`

**Interfaces, produces:**
- `Config` fields: `github_issues_enabled: bool`, `github_repo: str`, `github_app_id: str | None`, `github_app_installation_id: str | None`, `github_app_private_key_path: str`, `github_issues_per_user_per_day: int`, `github_issues_per_day: int`, `github_issues_per_turn: int`
- `class GitHubError(Exception)` with `.status: int | None` (None: no response) and `.maybe_applied: bool`
- `class GitHubAppClient(*, app_id, installation_id, key_path, repo, permissions: dict, http=None, clock=time.time, timeout_s=10.0)`
- `async GitHubAppClient.request(method: str, path: str, *, json: dict | None = None, params: dict | None = None) -> Any`. `path` is appended to `https://api.github.com`.

- [ ] **Step 1: Write failing tests** using `httpx.MockTransport` and an RSA key generated in the test:
  - `test_token_request_is_narrowed`: POST goes to `/app/installations/{id}/access_tokens` with body `{"repositories": ["revenant"], "permissions": {"issues": "write"}}`; the JWT verifies with the public key, `iss` is the app ID, `exp - iat <= 600`, and `iat` is 60s in the past.
  - `test_token_is_cached_until_five_minutes_before_expiry`, and `test_concurrent_requests_mint_one_token`.
  - `test_401_refreshes_the_token_once_then_fails`: exactly two API calls, then `GitHubError(status=401)`.
  - `test_timeout_after_sending_a_post_is_maybe_applied`: `httpx.ReadTimeout` on POST gives `maybe_applied=True`. `ConnectError`, any GET, and a failure while minting give `False`. A 5xx on POST gives `True`.
  - `test_total_time_is_bounded`: `timeout_s=0.05` with a hanging transport raises `GitHubError` within 1s.
  - `test_error_text_has_no_token_or_key`.
  - In `test_config.py`, `test_github_limits`, parametrized: unset gives 3/10/1; `"7"` gives 7; `"0"` gives 0; `"-1"`, `"x"` and `""` give the default, and the first two log a warning naming the variable.
  - `test_github_issues_need_complete_app_settings`: enabled without an app ID or installation ID loads as `github_issues_enabled=False` with an error log.
- [ ] **Step 2: Run them.** Expected: FAIL, module not found.
- [ ] **Step 3: Implement.** Read the key file when minting, not at startup. Send `Accept: application/vnd.github+json` and `User-Agent: revenant-factory`.
- [ ] **Step 4: Run them, then the full Python suite.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(agent): GitHub App client and settings`.

### Task 2: Issue tools

**Files:**
- Create: `agent-sidecar/src/github_issues.py`
- Test: `agent-sidecar/tests/test_github_issues.py`

**Interfaces:**
- Consumes: `GitHubAppClient.request`, `GitHubError` (Task 1).
- Produces:
  - `class IssueLedger(db)`: `async reserve(*, request_id, user_id, channel_id, title, per_user: int, per_day: int) -> str | None` returns None or the refusal code; `async finish(request_id, *, outcome: str, number: int | None, url: str | None)`; `ensure_indexes()`
  - `class GitHubIssues(client, ledger, *, repo, per_user, per_day, per_turn)`, one per process; classmethod `from_config(config, db) -> GitHubIssues | None`
  - `class GitHubIssueTools(service, *, user_id: str, channel_id: str, guides_read: Callable[[], bool])`, one per turn; `.created: int`; `.functions() -> list` of `github_find_issues(query: str) -> dict` and `github_create_issue(title: str, body: str, kind: str, not_duplicate: bool = False) -> dict`
  - `GITHUB_ISSUES_PREAMBLE: str`
- `github_posts` document (read by Task 4): `{request_id, requester_id, channel_id, title, outcome: "pending"|"created"|"maybe_created"|"failed", number, url, created_at}`

- [ ] **Step 1: Write failing tests** with `mongomock` and a fake client that records calls:
  - Create success returns exactly `{"number", "url", "title"}` from GitHub's response. The POST goes to `/repos/{repo}/issues` with labels `["bot-filed", kind]` and a body ending `<!-- revenant-request: <request_id> -->`.
  - `find` searches with `repo:{repo} is:issue` plus the query, and returns number, title, state and url for at most 10. A query containing `repo:other/x` can't widen it: every result whose `repository_url` is another repo is dropped.
  - Duplicates: matches and `not_duplicate=False` gives `{"error": "possible_duplicates", "candidates": [...]}` and no POST. `True` posts. If the search itself fails, it returns `unavailable` and doesn't post.
  - Refusals that make no GitHub call: `invalid_request` (kind not `bug`/`enhancement`; blank title or body; title over 256; body over 60000), `private_data` (15 or more digits in a row, in title or body), `private_source` (`guides_read()` is True), `unknown_requester` (user ID empty or not numeric), `turn_limit`.
  - `@name`, `@org/team` and `@here` get a zero-width space after the `@`, in title and body.
  - Limits: `user_limit` on the 4th by one person, `daily_limit` on the 11th overall, both reset at UTC midnight. `created`, `maybe_created` and `pending` rows count; `failed` rows don't. A limit of 0 refuses the first.
  - Two concurrent creates with one slot left give one POST.
  - Mongo error in `reserve` gives `unavailable` and no POST. Mongo error in `finish` still returns the created issue and logs at error.
  - `maybe_applied` failure: lists `/repos/{repo}/issues` with `state=all, sort=created, direction=desc, per_page=30` and looks for the request marker. Found returns the normal success. Not found, or the lookup fails, returns `{"error": "maybe_created", ...}` whose message says not to retry, and the row says `maybe_created`.
  - A definite failure (410, 404, 401, 403, 422) returns `unavailable` with a plain reason, and the row says `failed`.
  - `GITHUB_ISSUES_PREAMBLE` names both tools and contains `only when`, `public`, `maybe_created` and `possible_duplicates`.
- [ ] **Step 2: Run them.** Expected: FAIL, module not found.
- [ ] **Step 3: Implement.** Hold one process-wide `asyncio.Lock` across count and insert (the agent is single-replica). Run pymongo calls in `asyncio.to_thread`, bounded to 5s. The recovery lookup doesn't use search, because its index lags. The tool docstrings are what the model reads: say that the issue is public and the repo is fixed. Preamble content is the spec's "Prompt rules" paragraph plus how to handle each error code.
- [ ] **Step 4: Run them.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(agent): tools to find and file GitHub issues`.

### Task 3: Attach the tools to chat turns

**Files:**
- Modify: `agent-sidecar/src/agent.py`, `agent-sidecar/src/server.py`
- Test: `agent-sidecar/tests/test_github_issues_wiring.py`, `agent-sidecar/tests/test_server_chat_span.py`, `agent-sidecar/tests/test_job_template.py`

**Interfaces:**
- Consumes: Task 2's `GitHubIssues.from_config`, `GitHubIssueTools`, `GITHUB_ISSUES_PREAMBLE`.
- Produces: `ChannelVoiceAgent(..., github_issues=None)`; `AgentChatResult.github_issues_created: int = 0`; span attribute `github.issues.created` on every successful `agent.chat`.

- [ ] **Step 1: Write failing tests** (reuse the fake Agent/Runner approach in `test_agent_hangar_edits.py`):
  - With `github_issues=None`, tools and instruction are byte-identical to today.
  - With it set, both functions are attached and the preamble is in the instruction, whatever the Star Citizen tools state.
  - The requester is `process_chat`'s `user_id`; neither function has a user, member or repo parameter.
  - After an event carrying a `sc_org_guides` call, `github_create_issue` returns `private_source`, including when both calls are in the same event.
  - The span carries the count (1 and 0).
  - `build_job_spec(...)` serialized to JSON contains neither `github` nor `private-key`, in any case, with the GitHub variables set in the environment.
- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement.** Create `sc_tool_names` before the tools are built, so `guides_read` can be `lambda: "sc_org_guides" in sc_tool_names`; ADK yields a function-call event before running it. In `serve()`, build from config, call `ensure_indexes()` under the same guard as the trace store, and log `github_issues=enabled repo=…` or `disabled`.
- [ ] **Step 4: Run the full Python suite.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(agent): let chat turns file issues`.

### Task 4: Watcher in the bot

**Files:**
- Create: `services/GitHubAppClient.js`, `services/GitHubWatchService.js`
- Modify: `services/MongoService.js`, `config/config.js`, `bot.js`
- Test: `__tests__/services/GitHubAppClient.test.js`, `__tests__/services/GitHubWatchService.test.js`

**Interfaces:**
- Consumes: `github_posts` (Task 2), by `number`.
- Produces:
  - `config.githubWatch = { enabled, repo, appId, installationId, privateKeyPath, factoryLogins: string[], notifyUserId, intervalMs: 60000 }` from `GITHUB_WATCH_ENABLED`, the shared App variables, `GITHUB_FACTORY_LOGINS` (comma-separated) and `GITHUB_NOTIFY_USER_ID` (default: first of `BOT_ADMIN_USER_IDS`)
  - `new GitHubAppClient({ appId, installationId, privateKeyPath, repo, permissions })` with `async getAll(path, params) -> Array` (follows pages of 100)
  - `new GitHubWatchService({ github, mongoService, discordClient, config })` with `async start() -> boolean`, `stop()`, `async poll()`
  - `MongoService`: `getGitHubWatchState()`, `saveGitHubWatchState({ startedAt, since })`, `hasGitHubNotification(nodeId)`, `recordGitHubNotification(nodeId, url)`, `getGitHubPost(number)`. These throw on a Mongo error.

- [ ] **Step 1: Write failing tests** with fakes for GitHub, Mongo and Discord, and jest fake timers:
  - Client: token body is `{repositories: ["revenant"], permissions: {issues: "read", pull_requests: "read"}}`, RS256 JWT, cached until 5 minutes before expiry, follows a second page.
  - First start saves `startedAt = since = now` and sends nothing for older posts.
  - One DM each for an issue, a PR, an issue comment, a review comment and a submitted review by a factory login. None for other authors or for a pending review. Logins match case-insensitively.
  - The DM has the type, title, link and, when `getGitHubPost` finds a row, `<@requester>` and `<#channel>`. It is sent with `allowedMentions: { parse: [] }` and is at most 2000 characters.
  - The notification is recorded only after the send resolves. A crash in between sends again.
  - One failed send doesn't stop the others, `since` isn't advanced, the failure is logged at error, and the next poll sends only the failed one.
  - After a clean poll, `since` is the poll's start time minus 120s. A post seen twice in the overlap, or edited later, gives one DM. A post created before `startedAt` and edited now gives none.
  - A GitHub or Mongo error leaves `since` unchanged and never throws out of `poll()`.
  - A tick during a running poll is skipped.
  - `start()` returns false, with an error log naming the missing setting, when enabled without an app ID, installation ID, login or notify user. It returns false silently when disabled.
- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement.** Endpoints under `/repos/{repo}`: `/issues?state=all&sort=updated&direction=asc&since=` (PRs are the items with `pull_request`), `/issues/comments?sort=updated&direction=asc&since=`, `/pulls/comments?sort=updated&direction=asc&since=`, and `/pulls/{n}/reviews` for each PR in the first list. Use `submitted_at` for reviews and `created_at` otherwise. Sign with `node:crypto`; add no dependency. In `bot.js`, start it in the `ready` handler and stop it in `gracefulShutdown`, next to the Linkwarden poller.
- [ ] **Step 4: Run the full Node suite.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(bot): DM the owner about factory posts on GitHub`.

### Task 5: Manifests, docs and owner setup

**Files:**
- Modify: `k8s/sandbox/agent-deployment.yaml`, `k8s/sandbox/configmap-sandbox.yaml`, `AGENTS.md` (one table row and one rule; keep the file under 24 KB), `CLAUDE.md` (one import line), `features.md`, `README.md`, `docs/architecture.md`, `package.json`, `package-lock.json`
- Create: `docs/agents/software-factory.md`

- [ ] **Step 1: Tracked manifests.** Add the settings to `sandbox-config` (both pods load it) with both switches `"false"` and the IDs empty. Mount Secret `github-app-issues` read-only at `/var/secrets/github-app` in the agent, `optional: true`. Don't touch `k8s/overlays/deployed/`: the controller does that at deploy time.
- [ ] **Step 2: Write `docs/agents/software-factory.md`:** the stages and which exist, the rules enforced in code, every variable with its default, how DMs are delivered, how to switch each half off, and the owner's setup steps (create the App with Issues read/write and Pull requests read, no webhook; install on this repo only; load the key from outside the repo with `kubectl --context local create secret generic github-app-issues --from-file=private-key.pem=<path> -n discord-article-bot`; shred the local copy; create the `bot-filed` label). State that the watcher is enabled and checked before issue creation.
- [ ] **Step 3: Update the other docs** and run `npm version minor --no-git-tag-version`.
- [ ] **Step 4: Verify.** `kubectl --context local apply --dry-run=client -f k8s/sandbox/agent-deployment.yaml -f k8s/sandbox/configmap-sandbox.yaml` succeeds, `wc -c AGENTS.md` is under 24576, and both full suites pass.
- [ ] **Step 5: Commit** `docs: software factory stage 1 setup and guide`.

## After the tasks (controller, with the owner)

Whole-branch review, PR, owner merge, owner creates the App, deploy with the watcher on, check that a DM arrives, then enable issue creation and ask in Discord for the `/balance` issue.
