# Software factory, stage 2: tests on every PR

Status: approved by the owner 2026-12-19. Size: small.

## Why
A coding agent (stage 3) will open PRs. Until now only a secret scanner checked them. CI gives the owner, and later the review agent, test results to rely on.

## Design
- All four suites (bot, agent-sidecar, voice-sidecar, sc-knowledge) run on every PR and on `main`, in parallel, on the Node and Python versions the images use.
- A single `ci` job passes only if all of them pass. The ruleset on `main` requires it, added once it had passed on a real PR.
- Bot tests stop loading `.env`. Ten of 86 files passed only where one existed, and local runs had real credentials loaded.
- The repo is public, so PR code is untrusted: `pull_request` only, read-only token, no secrets, actions pinned by commit.
- No suite calls a real API. Checked by running all four with no network.

## Approaches
- **GitHub-hosted runners (picked).** Free for public repos, and nothing of ours is exposed.
- **Self-hosted runner in the home cluster.** Rejected: it would run strangers' PR code on the home network.
- **Skip suites by changed path.** Rejected: a skipped required check can block or wrongly pass a PR.

## Not included
Image builds and deploys (stage 5), evals and smoke tests (they spend credit).

## Accepted risk
Python dependencies are minimum versions, so a new release can fail an unrelated PR. It also warns us before a deploy does.

## For stage 3
The coding agent's App must not have the Workflows permission, so it can't edit this check.
