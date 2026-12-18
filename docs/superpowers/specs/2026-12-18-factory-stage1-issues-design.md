# Software factory, stage 1: the bot files issues and the owner is told

Status: approved by the owner 2026-12-18. Size: small project.

## Why
Members ask the bot to change itself. On 2026-12-18 a request for `/balance` ended in throwaway sandbox code and "ready for review" with nothing to review. This is the first step of a small agentic software factory, using this hobby project as the test bed.

End state (owner): the bot files a descriptive issue; a coding agent picks it up and opens a PR; CI runs; a review agent approves or not; merging triggers CD. Stages hand off only through GitHub, so each can be built, replaced or switched off alone. Build order: **1 issues and DMs**, 2 CI, 3 coding agent, 4 review agent (notes only, no merge permission at first), 5 CD with rollback. Stages 2 to 5 get their own designs.

## Goals
- Asking the bot in chat for an issue creates a useful GitHub issue, and the reply carries its real link.
- The owner gets a Discord DM for everything a factory account posts on GitHub.

## Non-goals
- Acting on issues. Nothing picks them up yet.
- PRs, code changes, closing, editing or commenting on issues. Voice. Other repositories.

## Anti-goals
- Claiming an issue exists when it doesn't.
- Private data (Discord IDs, chat quotes, org guide content) in this public repo.
- A GitHub credential reachable from the sandbox or the model.

## Approaches
DMs:
- **A. The bot DMs when it files something.** Instant and simple, but each later agent must repeat it and a crash after posting loses the DM.
- **B. The bot watches the repo for posts by factory accounts. Picked by the owner.** Covers every stage and can't be skipped by an agent; up to about a minute late.

Identity: one GitHub App per role, not the owner's token (decided by Claude, stated to the owner). An author can't approve their own PR, so the coder and reviewer must differ later.

## Design

### Credential
A GitHub App installed on `akirasoft1/revenant` only. Permissions: Issues read/write, Pull requests read, Metadata read. No Contents. The private key lives only in Kubernetes Secret `github-app-issues`, mounted in the agent and bot pods. The bot narrows its installation tokens to read-only when minting them.

### Issue tools (`agent-sidecar/src/github_issues.py`, modelled on `hangar_edit.py`)
- `github_find_issues(query)`: open and closed issues in the repo.
- `github_create_issue(title, body, kind, not_duplicate=False)`: `kind` is `bug` or `enhancement`. The repo is fixed in config and is never an argument.

Enforced in code, not by prompt:
- Create searches first. Likely matches are returned as `possible_duplicates` and nothing is posted unless `not_duplicate=True`.
- Text containing a run of 15 or more digits is refused; `@name` is neutralised so nobody is pinged, and references to other repositories are broken so nothing appears on their issues.
- Refused in any turn that called `sc_org_guides`, and in the same channel for a cooldown after the last such call, because the guides answer is in the next turn's history.
- At most 2 failed attempts per turn.
- Limits, each set by an environment variable on the agent (in the `sandbox-config` ConfigMap, read at startup):

  | Variable | Default | Limits |
  |---|---|---|
  | `GITHUB_ISSUES_PER_USER_PER_DAY` | 3 | issues one person can have filed per UTC day |
  | `GITHUB_ISSUES_PER_DAY` | 10 | issues in total per UTC day |
  | `GITHUB_ISSUES_PER_TURN` | 1 | issues in one chat turn |
  | `GITHUB_ISSUES_GUIDES_COOLDOWN_MINUTES` | 30 | minutes a channel can't file after its chat used the org guides |

  `0` blocks creation; for the cooldown, `0` turns only the cooldown off. A negative or non-numeric value is logged and the default is used, so a typo can't remove a limit.
- The requester is bound from `ChatRequest.user_id`, never a tool argument.
- Each call is bounded to 10s. A timeout returns `maybe_created`, which must not be retried blindly. The body carries a hidden request ID, and the tool looks for it before reporting the outcome.

Every attempt that reaches GitHub is recorded in Mongo `github_posts` (request ID, requester, channel, issue number, URL, outcome). The limits count these rows. If Mongo is down, creation is refused.

Prompt rules: file only when someone asks for an issue, or accepts an offer to file one. Describe the problem, the wanted behaviour, how to tell it works, and open questions. Don't quote chat or name members. Give the returned URL or say it failed.

Fallback rule: whenever direct OpenAI answers a channel-voice chat instead of the agent, its prompt says it can't file or look up issues, run code or change itself, must say so if asked, and can't confirm whether something asked for just before went through.

Issues get labels `bot-filed` plus the kind.

### Watcher (`services/GitHubWatchService.js`, in the bot)
- Every 60s, reads issues, PRs, comments, review comments and reviews updated since a saved cursor, and keeps those written by a login in `GITHUB_FACTORY_LOGINS`.
- Sends one DM per new post to `GITHUB_NOTIFY_USER_ID`: what it is, title, link and, when `github_posts` has it, who asked and where.
- Doesn't use the repository Events API, which can lag by hours.
- Sends, then records the GitHub node ID in `github_notifications`. A crash in between can repeat a DM but never lose one. A failed DM is retried on the next poll and logged at error. The cursor advances only past delivered posts.
- The first start sets the cursor to now, so there is no backlog of DMs.
- Edits to an existing post don't send a DM.

### Switches
`GITHUB_ISSUES_ENABLED` (agent) and `GITHUB_WATCH_ENABLED` (bot), both default `false`. Issue creation must not be enabled before the watcher works.

### Observability
`github.issues.created` on the `agent.chat` span; logs for each create, refusal and DM.

## Testing
- Unit tests for every rule under "Enforced in code" (including each limit's override, `0` and invalid values), the timeout path, cursor and crash ordering, author filtering and DM retry.
- A test that the sandbox job spec carries no GitHub credential.
- Live: ask in Discord for the `/balance` issue, then check the issue, the reply's link and the DM.

## Owner setup
Create and install the GitHub App, and put its private key straight into the Secret, never in the repo tree. Claude provides exact steps.

## Calls made by Claude, for the owner to check
- Anyone in the channel can ask, with no confirmation step.
- The default limits above (the owner asked for them to be configurable).
- The issue doesn't name the requester; the DM does.
- When the agent is down and chat falls back to direct OpenAI, issues can't be filed.

## Left to the builder
Duplicate matching, DM wording, module layout inside these files, Mongo indexes.
