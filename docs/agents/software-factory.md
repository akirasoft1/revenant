# Software factory (GitHub issues and owner DMs)

Written 2026-12-18 with stage 1. Claude Code imports this file through `CLAUDE.md`; other agents should read it before changing `agent-sidecar/src/github_issues.py`, `agent-sidecar/src/github_app.py`, `services/GitHubWatchService.js` or `services/GitHubAppClient.js`. Design: `docs/superpowers/specs/2026-12-18-factory-stage1-issues-design.md` (the code wins where they differ).

## Stages

The end state is: the bot files an issue, a coding agent opens a PR, CI runs, a review agent approves or not, merging runs CD. The stages talk only through GitHub, so each can be built, replaced or switched off alone.

| Stage | What | State |
|---|---|---|
| 1 | The bot files issues when asked; the owner gets a DM for every post by a factory account | built |
| 2 to 5 | CI, coding agent, review agent (notes only, no merge permission at first), CD with rollback | not started |

Nothing picks up an issue yet. The bot cannot open PRs, comment, edit or close.

## Credential

One GitHub App (Issues read/write, Pull requests read, Metadata read; no Contents, no webhook), installed on `akirasoft1/revenant` only. The private key lives only in Secret `github-app-issues`. Both pods mint short-lived installation tokens narrowed to the repo: the agent asks for `issues: write`, the bot for `issues: read` and `pull_requests: read`. The key is read from disk at mint time, so a rotated Secret needs no restart. The sandbox jobs get no GitHub credential (pinned by `test_sandbox_job_spec_never_mentions_github_or_the_key` in `agent-sidecar/tests/test_github_issues_wiring.py`). Never log a token or key.

## Issue tools (agent sidecar)

`github_find_issues(query)` searches open and closed issues (GitHub search, at most 10). `github_create_issue(title, body, kind, not_duplicate=False)` files one; `kind` is `bug` or `enhancement`, labels are `bot-filed` plus the kind. The repo (`GITHUB_REPO`) and the requester (`ChatRequest.user_id`) are never arguments. Rules enforced in code, whatever the model passes:

- **Duplicate check:** create compares the title with the repo's 100 newest issues (open and closed, PRs skipped) IN CODE and returns `possible_duplicates` instead of posting, unless `not_duplicate=True`. It does not use GitHub search, because search needs every word to match, its index lags new issues, and the title would be parsed as search syntax. Older issues than the newest 100 are not checked.
- Text with a run of 15 or more digits is refused (`private_data`). `@name` is neutralised so nobody is pinged. A turn that called `sc_org_guides` cannot file (`private_source`). An unknown requester is refused.
- **Limits** (`0` blocks; negative or non-numeric logs a warning and uses the default): see the table. They are counted from Mongo `github_posts` per UTC day under one process-wide lock; `pending`, `created` and `maybe_created` rows count, `failed` rows do not. If Mongo is down, nothing is filed.
- A write with an unknown outcome (timeout, 5xx) is never retried: the body carries a hidden request marker and the tool looks for it among the newest 30 issues, else returns `maybe_created`. A refused call, and a failed one, costs no limit slot.
- Tools never raise; errors are `{"error": code, "message": text}`. If the agent is down and chat falls back to direct OpenAI, no issue can be filed.

Every attempt that reaches GitHub is a row in `github_posts` in database `discord` (request ID, requester, channel, number, URL, outcome). The span attribute `github.issues.created` is on `agent.chat`.

## Watcher (bot)

`GitHubWatchService` polls every 60s (not configurable) the issues, PRs, comments and review comments updated since a saved cursor, plus the reviews of each PR in that window, and DMs `GITHUB_NOTIFY_USER_ID` once per new post by a login in `GITHUB_FACTORY_LOGINS`: kind, title, link, and (for issues the agent filed) who asked and in which channel. It does not use the Events API, which can lag by hours.

- **`GITHUB_FACTORY_LOGINS` must use the `<app-slug>[bot]` form** (for example `my-app-slug[bot]`): that is how GitHub reports an App's posts. A bare slug matches nothing. The only sign is a warning at startup ("has no [bot] suffix"), so every post by the App is silently ignored; check the log after enabling. A normal user account is a bare login and is fine.
- Send first, then record the GitHub node ID in `github_notifications`: a crash can repeat a DM, never lose one. A failed DM is logged at error and retried next poll; the cursor (`github_watch_state`) only moves past a poll where every DM went out.
- The first poll after the very first start only sets the cursor to now: no backlog. Restarts keep the cursor. Posts older than the first start are never announced. Edits do not send a DM.
- It does not start (error in the log) when `GITHUB_APP_ID`, `GITHUB_APP_INSTALLATION_ID`, `GITHUB_FACTORY_LOGINS` or a notify user is missing.
- A DM is a title line (flattened to one line, Markdown and mentions escaped, so nothing can ping anyone), the link and, when known, a requester line.

## Variables

Set in ConfigMap `sandbox-config` (tracked placeholders in `k8s/sandbox/configmap-sandbox.yaml`; real values in the deployed overlay). Both pods read them: the agent for issues, the bot for the watcher.

| Variable | Default | Used by | Meaning |
|---|---|---|---|
| `GITHUB_REPO` | `akirasoft1/revenant` | both | The one repo. |
| `GITHUB_APP_ID` | empty | both | The App ID. |
| `GITHUB_APP_INSTALLATION_ID` | empty | both | The installation ID. |
| `GITHUB_APP_PRIVATE_KEY_PATH` | `/var/secrets/github-app/private-key.pem` | both | Key file in the mounted Secret. |
| `GITHUB_ISSUES_ENABLED` | `false` | agent | Off means no tool and no prompt text. With it on but an ID missing, the agent logs an error and stays off. |
| `GITHUB_ISSUES_PER_USER_PER_DAY` | `3` | agent | Issues one person can have filed per UTC day. |
| `GITHUB_ISSUES_PER_DAY` | `10` | agent | Issues in total per UTC day. |
| `GITHUB_ISSUES_PER_TURN` | `1` | agent | Issues in one chat turn. |
| `GITHUB_WATCH_ENABLED` | `false` | bot | Off means no poller. |
| `GITHUB_FACTORY_LOGINS` | empty | bot | Comma-separated, case-insensitive; `<app-slug>[bot]` form. |
| `GITHUB_NOTIFY_USER_ID` | first of `BOT_ADMIN_USER_IDS` | bot | Discord user who gets the DMs. |

## Switching off

- Stop filing: `GITHUB_ISSUES_ENABLED=false`, restart the agent sidecar. The tools and prompt text disappear. Or set a limit to `0` to keep the tools but block creation.
- Stop DMs: `GITHUB_WATCH_ENABLED=false`, restart the bot. Posts made while it is off are announced when it is turned back on, because the saved cursor is kept.
- Emergency stop: uninstall the App (that stops it at GitHub), or turn the switch off and restart the pod. Deleting only the Secret is not enough: a token already minted stays usable for up to about an hour.

## Deploying

- **Mount the Secret in BOTH deployed Deployments**, agent and bot, read-only at `/var/secrets/github-app` (the watcher signs its own tokens too). Both are deployed from `k8s/overlays/deployed/` (`agent-deployment.yaml` and the bot `deployment.yaml`), which have no GitHub mount; the tracked `k8s/sandbox/agent-deployment.yaml` has it (`optional: true`) but the tracked bot Deployment (`k8s/base/deployment.yaml`) is out of date. Add the Secret volume and mount to both deployed files before enabling anything. Without it the key read fails.
- Egress to `api.github.com` on 443 is already allowed by both live NetworkPolicies (public 443); nothing to add. The deployed bot Deployment already reads `sandbox-config`.
- Rollout order: watcher on, check a DM arrives, then issue creation on. Issue creation must not be enabled before the watcher is known to work.

## Owner setup

1. On GitHub: Settings, Developer settings, GitHub Apps, New GitHub App. Name it (for example `revenant-issues`). Homepage URL: the repo URL. Untick Webhook Active. Repository permissions: Issues Read and write, Pull requests Read-only (Metadata is read-only automatically). Leave everything else off. "Where can this App be installed": Only on this account. Create it.
2. **App ID:** on the App's settings page, under About, "App ID" (a number). **Slug:** the last part of the App's public URL, `https://github.com/apps/<app-slug>`. The login to watch is `<app-slug>[bot]`.
3. On the same page, Private keys, Generate a private key. A `.pem` downloads. The browser saves it to Downloads, which under WSL is on the Windows side. MOVE it (don't copy) to a folder outside the repo such as `~/secrets/`, run `chmod 600` on it, and make sure nothing is left in Downloads or the Recycle Bin. Never put it under `/home/ubuntu/workspace/revenant`.
4. Install App (left menu), install on your account, "Only select repositories", choose `revenant`. **Installation ID:** after installing you land on `https://github.com/settings/installations/<INSTALLATION_ID>`; the number at the end is it.
5. Create the label (the filer sets `bot-filed` on every issue):
   `gh label create bot-filed --repo akirasoft1/revenant --description "Filed by the bot" --color ededed`
6. Load the key into the cluster, then destroy the local copy:
   ```bash
   kubectl --context local create secret generic github-app-issues \
     --from-file=private-key.pem=/path/outside/repo/private-key.pem -n discord-article-bot
   shred -u /path/outside/repo/private-key.pem
   ```
7. In the deployed overlay: put `GITHUB_APP_ID`, `GITHUB_APP_INSTALLATION_ID`, `GITHUB_FACTORY_LOGINS=<app-slug>[bot]` and `GITHUB_NOTIFY_USER_ID` (your Discord user ID) in `sandbox-config`, add the Secret volume and mount to BOTH the agent and the bot Deployments (`/var/secrets/github-app`, read-only), apply them, and set `GITHUB_WATCH_ENABLED=true`. Restart the bot. Look for `GitHub watcher started for ... watching: <app-slug>[bot]` with no `[bot]` warning.
8. **Check that a DM arrives without enabling issue creation.** Temporarily add your own GitHub login to `GITHUB_FACTORY_LOGINS` (comma-separated; a bare login only logs a warning), restart the bot, then comment on any existing issue or PR in the repo (the comment must be made after the bot starts; on the very first start of the watcher, wait a minute first, because the first poll only sets the cursor). Within about a minute you get a DM and the log shows `notified about comment`. While your login is in the list, your other posts in this repo also send DMs. This exercises the App key, the token mint, the Mongo cursor and Discord delivery. Then remove your login and restart.
9. Only then set `GITHUB_ISSUES_ENABLED=true` and restart the agent sidecar. Ask in Discord for an issue; check the reply's link, the issue (labels `bot-filed` and its kind) and the DM, which names who asked.
