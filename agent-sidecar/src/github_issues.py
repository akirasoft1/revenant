"""GitHub issue tools for the text agent (software factory stage 1).

Two ADK function tools, `github_find_issues(query)` and
`github_create_issue(title, body, kind, not_duplicate=False)`, let a channel
member have the bot file an issue in ONE fixed, PUBLIC repo. The model calls
them, so every rule lives in code and holds whatever it passes:

- the repo comes from config, never an argument; the requester is bound per
  turn (`ChatRequest.user_id`), never an argument;
- local refusals (bad kind, blank/oversized text, 15+ digit runs, a turn or
  recently a channel that read the private org guides, unknown requester,
  per-turn caps on issues and on failed attempts) and the duplicate search all
  happen BEFORE a limit slot is reserved, so a refused call costs nothing;
- per-user and per-day limits are counted from Mongo `github_posts` rows
  (`pending`, `created` and `maybe_created` count; `failed` does not), under
  one process-wide lock held across count and insert (the agent is
  single-replica `Recreate`);
- `@mentions` are neutralised so the bot can't ping anyone, and so are
  references to other repos, which would leave an event on their issues;
- a write whose outcome is unknown (timeout, 5xx) is never retried: the body
  carries a hidden request marker and the tool looks the issue up by it
  (a list call, not search, whose index lags) before reporting.

Nothing here raises into the turn; errors are `{"error": code, "message": text}`.
`github_posts` documents are read by the bot's watcher.
"""
import asyncio
import logging
import math
import re
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Callable

from .github_app import GitHubAppClient, GitHubError

log = logging.getLogger(__name__)

KINDS = ("bug", "enhancement")
MAX_TITLE = 256
MAX_BODY = 60000
MAX_RESULTS = 10
_MONGO_TIMEOUT_S = 5.0
_SEARCH_QUERY_CHARS = 200  # GitHub caps a whole search query at 256
_DIGIT_RUN = re.compile(r"\d{15,}")  # a Discord ID or similar
_DISCORD_ID = re.compile(r"[0-9]{1,32}")
# Markdown decodes these to "@", so they can form a mention too.
_AT_ENTITY = re.compile(r"(?:&#0*64(?![0-9])|&#[xX]0*40(?![0-9a-fA-F])|&commat);?")
_MENTION = re.compile(r"@(?=[\w&])")  # "@&#115;omeone" decodes to a mention as well
# Any other character reference: it could spell part of a cross-repo reference.
_ENTITY = re.compile(r"&(?=#|\w+;)")
# "#12" stays a link to our own issue only after a character that can't end a
# repo name, whatever Markdown makes of it ("\\" disappears, "_" is a name).
_JOINED_ISSUE_NUMBER = re.compile(r"(?<=[^ \t\r\n(\[*,#])#(?=\d)")
_GITHUB_HOST = re.compile(r"(github)(?=(?:%2e|\W){1,3}com)", re.IGNORECASE)
_PATH_ESCAPE = re.compile(r"/\.\.|%2e|\\", re.IGNORECASE)
_WORD = re.compile(r"[^\W_]{3,}")
_STOPWORDS = frozenset(
    "add fix bug feature support command issue the and for with when this that from into can should "
    "not are was has have our out use using make new".split())
TURN_LIMIT_MESSAGE = "The limit on filing issues in one turn has been reached; this one was not filed."
FAILURE_LIMIT_MESSAGE = ("Filing has failed too many times in this turn, so I stopped trying. "
                         "Nothing was filed for this request.")
_MAX_FAILURES_PER_TURN = 2
_COUNTED = ["pending", "created", "maybe_created"]


def _marker(request_id: str) -> str:
    return f"<!-- revenant-request: {request_id} -->"


def _neutralise_mentions(text: str) -> str:
    return _MENTION.sub("@\u200b", _AT_ENTITY.sub("@", text))


def _neutralise_foreign_refs(text: str, repo: str) -> str:
    """Break what GitHub would link to another repo: `o/r#1`, `o/r@sha` (broken as a mention) and
    github.com URLs. Errs towards breaking; `#12` and URLs of `repo` keep working."""
    text = _JOINED_ISSUE_NUMBER.sub("#\u200b", _ENTITY.sub("&\u200b", text))
    own_url = re.compile(rf"github\.com/{re.escape(repo)}(?![\w%-]|\.\w)", re.IGNORECASE)

    def fix(match: re.Match) -> str:
        token = match.group()
        if _GITHUB_HOST.search(own_url.sub(" ", token)) or _PATH_ESCAPE.search(token):
            return _GITHUB_HOST.sub("\\1\u200b", token)
        return token

    return re.sub(r"\S+", fix, text)


def _error(code: str, message: str) -> dict:
    return {"error": code, "message": message}


def _utc_midnight(now: datetime) -> datetime:
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


class IssueLedger:
    """`github_posts`: one row per attempt that may reach GitHub."""

    def __init__(self, db, *, now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)) -> None:
        self._coll = db.github_posts
        self._now = now
        self._lock = asyncio.Lock()

    def ensure_indexes(self) -> None:
        self._coll.create_index("request_id", unique=True)
        self._coll.create_index([("requester_id", 1), ("created_at", -1)])
        self._coll.create_index([("created_at", -1)])

    async def _run(self, fn, *args, **kwargs):
        return await asyncio.wait_for(asyncio.to_thread(fn, *args, **kwargs), _MONGO_TIMEOUT_S)

    async def reserve(self, *, request_id: str, user_id: str, channel_id: str, title: str,
                      per_user: int, per_day: int) -> str | None:
        """Insert a `pending` row, or return `user_limit` / `daily_limit`. Raises if Mongo fails."""
        async with self._lock:
            now = self._now()
            since = _utc_midnight(now)
            base = {"created_at": {"$gte": since}, "outcome": {"$in": _COUNTED}}
            if await self._run(self._coll.count_documents, {**base, "requester_id": user_id}) >= per_user:
                return "user_limit"
            if await self._run(self._coll.count_documents, base) >= per_day:
                return "daily_limit"
            await self._run(self._coll.insert_one, {
                "request_id": request_id, "requester_id": user_id, "channel_id": channel_id,
                "title": title, "outcome": "pending", "number": None, "url": None, "created_at": now})
            return None

    async def finish(self, request_id: str, *, outcome: str, number: int | None, url: str | None) -> None:
        await self._run(self._coll.update_one, {"request_id": request_id},
                        {"$set": {"outcome": outcome, "number": number, "url": url}})


class GitHubIssues:
    """Process-wide state: the GitHub client, the ledger and the limits."""

    def __init__(self, client, ledger: IssueLedger, *, repo: str, per_user: int, per_day: int,
                 per_turn: int, guides_cooldown_minutes: int,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.client = client
        self.ledger = ledger
        self.repo = repo
        self.per_user = per_user
        self.per_day = per_day
        self.per_turn = per_turn
        self.guides_cooldown_minutes = guides_cooldown_minutes
        self._clock = clock
        self._guides_read_at: dict[str, float] = {}  # channel ID -> last sc_org_guides call

    def note_guides_read(self, channel_id: str) -> None:
        """Start (or restart) the channel's cooldown: what the guides said is in its history now."""
        self._drop_expired_guides_reads()
        if self.guides_cooldown_minutes > 0:
            self._guides_read_at[channel_id] = self._clock()

    def guides_wait_minutes(self, channel_id: str) -> int:
        """Whole minutes until `channel_id` may file again; 0 when it may now."""
        self._drop_expired_guides_reads()
        read_at = self._guides_read_at.get(channel_id)
        if read_at is None:
            return 0
        return math.ceil((read_at + self.guides_cooldown_minutes * 60 - self._clock()) / 60)

    def _drop_expired_guides_reads(self) -> None:
        oldest = self._clock() - self.guides_cooldown_minutes * 60
        self._guides_read_at = {c: t for c, t in self._guides_read_at.items() if t > oldest}

    @classmethod
    def from_config(cls, config, db) -> "GitHubIssues | None":
        if not (getattr(config, "github_issues_enabled", False) and config.github_app_id
                and config.github_app_installation_id):
            return None
        try:
            with open(config.github_app_private_key_path, "rb") as f:
                f.read(1)
        except OSError as e:  # carry on: the key is read again at each mint
            log.error("GitHub App private key %s can't be read (%s); filing issues will fail until it can",
                      config.github_app_private_key_path, type(e).__name__)
        client = GitHubAppClient(
            app_id=config.github_app_id, installation_id=config.github_app_installation_id,
            key_path=config.github_app_private_key_path, repo=config.github_repo,
            permissions={"issues": "write"})
        ledger = IssueLedger(db)
        try:
            ledger.ensure_indexes()
        except Exception as e:  # noqa: BLE001 -- Mongo may be briefly down; limits still work unindexed
            log.warning("github_posts index creation failed: %s: %s", type(e).__name__, e)
        return cls(client, ledger, repo=config.github_repo, per_user=config.github_issues_per_user_per_day,
                   per_day=config.github_issues_per_day, per_turn=config.github_issues_per_turn,
                   guides_cooldown_minutes=config.github_issues_guides_cooldown_minutes)

    async def search(self, text: str) -> list[dict]:
        """Open and closed issues in OUR repo matching `text`; at most 10. Raises GitHubError."""
        data = await self.client.request("GET", "/search/issues", params={
            "q": f"repo:{self.repo} is:issue {text[:_SEARCH_QUERY_CHARS]}", "per_page": MAX_RESULTS})
        items = data.get("items") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise GitHubError("GitHub search returned an unexpected body")
        suffix = f"/repos/{self.repo}".lower()
        out = []
        for it in items:
            # `repo:other/x` inside the query can widen the search; drop anything outside our repo.
            if (not isinstance(it, dict) or "pull_request" in it
                    or not str(it.get("repository_url", "")).lower().endswith(suffix)):
                continue
            out.append({"number": it.get("number"), "title": it.get("title"),
                        "state": it.get("state"), "url": it.get("html_url")})
        return out[:MAX_RESULTS]

    async def find_duplicates(self, title: str) -> list[dict]:
        """Existing issues (open or closed) whose titles overlap `title`; best 10. Raises GitHubError.

        Compared in code over the newest 100 issues, not by GitHub search: search needs every word
        to match, its index lags, and the title would be parsed as search syntax.
        """
        items = await self.client.request(
            "GET", f"/repos/{self.repo}/issues",
            params={"state": "all", "sort": "created", "direction": "desc", "per_page": 100})
        if not isinstance(items, list):
            raise GitHubError("GitHub issue list returned an unexpected body")
        mine = _title_words(title)
        scored = []
        for it in items:
            if not isinstance(it, dict) or "pull_request" in it:
                continue
            score = _title_overlap(mine, _title_words(str(it.get("title") or "")))
            if score:
                scored.append((score, {"number": it.get("number"), "title": it.get("title"),
                                       "state": it.get("state"), "url": it.get("html_url")}))
        scored.sort(key=lambda t: t[0], reverse=True)
        return [c for _, c in scored[:MAX_RESULTS]]

    async def recover(self, request_id: str) -> dict | None:
        """Find the issue carrying this request's marker among the newest 30, or None."""
        marker = _marker(request_id)
        items = await self.client.request(
            "GET", f"/repos/{self.repo}/issues",
            params={"state": "all", "sort": "created", "direction": "desc", "per_page": 30})
        for it in items if isinstance(items, list) else []:
            if (isinstance(it, dict) and "pull_request" not in it
                    and str(it.get("body") or "").rstrip().endswith(marker)
                    and _valid_created(it)):
                return it
        return None


def _title_words(title: str) -> frozenset:
    return frozenset(w for w in _WORD.findall(title.lower()) if w not in _STOPWORDS)


def _title_overlap(a: frozenset, b: frozenset) -> tuple[int, float] | None:
    """A sortable score when the titles look like the same request, else None."""
    if not a or not b:
        return None
    shared = len(a & b)
    smaller = min(len(a), len(b))
    if a == b or (smaller == 1 and shared >= 1) or (shared >= 2 and shared * 2 >= smaller):
        return shared, shared / smaller
    return None


def _valid_created(resp: Any) -> bool:
    return (isinstance(resp, dict) and isinstance(resp.get("number"), int)
            and not isinstance(resp.get("number"), bool)
            and isinstance(resp.get("html_url"), str) and resp["html_url"].startswith("https://"))


def _failure_reason(e: GitHubError) -> str:
    return {
        401: "GitHub rejected the bot's credentials.",
        403: "GitHub refused the request (permissions or rate limit).",
        404: "GitHub could not find the repository.",
        410: "Issues are turned off for the repository.",
        422: "GitHub rejected the issue as invalid.",
    }.get(e.status or 0, "GitHub could not be reached.")


GITHUB_ISSUES_PREAMBLE = """## Filing GitHub issues

You have two tools for the bot's own GitHub repository: github_find_issues(query) and \
github_create_issue(title, body, kind, not_duplicate). The repository is fixed; you cannot choose it. \
Everything you post is public (the repository is public), so never include private information.

Call github_create_issue only when someone asks you to file an issue, or accepts your offer to file one. \
Never file one on your own initiative, and offer rather than file when you merely notice a problem.

Write the issue so a developer can act on it from the issue alone: the problem, the behaviour wanted, \
how to tell it works, and open questions. Do not quote the chat and do not name members. kind is "bug" \
or "enhancement". Never paste IDs, tokens, or anything private, and never file from anything you learned \
from the org's private guides.

After the call, give the person the returned URL, or say plainly that it failed. \
An issue is a request, not a change: what it asks for does not exist yet. Say you filed the request, and never \
describe the requested behaviour in the present tense as if it already works ("it would save your balance", \
not "it saves your balance").

Handle each error:
- possible_duplicates: show the candidates. If one is the same request, point to it and do not file. \
Only if none match, call again with not_duplicate=true.
- maybe_created: the issue may or may not exist. Do NOT call github_create_issue again. Say it is unconfirmed \
and ask the person to check the repository.
- user_limit, daily_limit, turn_limit: say what the message says; do not retry.
- private_data, private_source, invalid_request: fix the text or explain you cannot file this; do not work around it.
- unavailable, unknown_requester: say you could not file the issue.
"""


class GitHubIssueTools:
    """The two issue tools for ONE turn, bound to that turn's speaker."""

    def __init__(self, service: GitHubIssues, *, user_id: str, channel_id: str,
                 guides_read: Callable[[], bool]) -> None:
        self._svc = service
        uid = (user_id or "").strip()
        self._user_id = uid if _DISCORD_ID.fullmatch(uid) else None
        self._channel_id = str(channel_id or "")
        self._guides_read = guides_read
        # Creations this turn that are created, maybe created or in flight (the per-turn limit).
        self._slots = 0
        # Attempts this turn that definitely failed.
        self._failures = 0
        # Issues this turn confirmed as created.
        self.created = 0

    def _refuse(self, code: str, message: str) -> dict:
        log.info("github issue refused: user=%s code=%s", self._user_id, code)
        return _error(code, message)

    def _local_refusal(self, title: str, body: str, kind: str) -> dict | None:
        if kind not in KINDS:
            return self._refuse("invalid_request", 'kind must be "bug" or "enhancement".')
        if not title or not body:
            return self._refuse("invalid_request", "Both a title and a body are required.")
        if len(title) > MAX_TITLE or len(body) > MAX_BODY:
            return self._refuse("invalid_request",
                                f"The title may be at most {MAX_TITLE} characters and the body {MAX_BODY}.")
        if _DIGIT_RUN.search(title) or _DIGIT_RUN.search(body):
            return self._refuse("private_data", "The text contains a long run of digits (it may be an ID "
                                "or other private data). Remove it and try again.")
        if self._guides_read():
            return self._refuse("private_source", "This conversation used the org's private guides, so "
                                "nothing from it can go into a public issue.")
        wait = self._svc.guides_wait_minutes(self._channel_id)
        if wait:
            return self._refuse("private_source", "This channel recently used the org's private guides, so "
                                "nothing from it can go into a public issue yet. Try again in about "
                                f"{wait} minute{'' if wait == 1 else 's'}.")
        if self._user_id is None:
            return self._refuse("unknown_requester", "I can't tell who is asking, so I can't file an issue.")
        return self._turn_refusal()

    def _turn_refusal(self) -> dict | None:
        if self._failures >= _MAX_FAILURES_PER_TURN:
            return self._refuse("turn_limit", FAILURE_LIMIT_MESSAGE)
        if self._slots >= self._svc.per_turn:
            return self._refuse("turn_limit", TURN_LIMIT_MESSAGE)
        return None

    async def _create(self, title: str, body: str, kind: str, not_duplicate: Any) -> dict:
        svc = self._svc
        title = _neutralise_foreign_refs(_neutralise_mentions(" ".join(str(title or "").split())), svc.repo)
        body = _neutralise_foreign_refs(_neutralise_mentions(str(body or "").strip()), svc.repo)
        kind = str(kind or "").strip()
        refusal = self._local_refusal(title, body, kind)
        if refusal:
            return refusal

        if not_duplicate is not True:  # a model may pass "false", which is truthy
            try:
                candidates = await svc.find_duplicates(title)
            except Exception as e:  # noqa: BLE001
                log.warning("github duplicate search failed: %s: %s", type(e).__name__, e)
                return _error("unavailable", "I couldn't check for duplicate issues, so I didn't file anything.")
            if candidates:
                log.info("github issue refused: user=%s code=possible_duplicates candidates=%s",
                         self._user_id, [c["number"] for c in candidates])
                return {"error": "possible_duplicates", "candidates": candidates,
                        "message": "These existing issues may already cover this. If one matches, point "
                                   "the person to it; otherwise call again with not_duplicate=true."}

        # Take the turn slot with no await between check and increment, so
        # parallel calls in one turn cannot both pass.
        refusal = self._turn_refusal()
        if refusal:
            return refusal
        self._slots += 1
        request_id = uuid.uuid4().hex
        try:
            refused = await svc.ledger.reserve(
                request_id=request_id, user_id=self._user_id, channel_id=self._channel_id, title=title,
                per_user=svc.per_user, per_day=svc.per_day)
        except BaseException as e:
            self._slots -= 1
            if isinstance(e, Exception):
                log.error("github_posts reserve failed, nothing posted: %s: %s", type(e).__name__, e)
                return _error("unavailable", "I couldn't record the request, so I didn't file anything.")
            raise
        if refused:
            self._slots -= 1
            message = ("You've reached the limit of issues one person can file today." if refused == "user_limit"
                       else "The bot has reached its daily limit of filed issues.")
            return self._refuse(refused, message)
        return await self._post(request_id, title, body, kind)

    async def _finish(self, request_id: str, outcome: str, number: int | None, url: str | None) -> None:
        try:
            await self._svc.ledger.finish(request_id, outcome=outcome, number=number, url=url)
        except Exception as e:  # noqa: BLE001 -- the issue exists regardless; report it
            log.error("github_posts finish failed (request %s, outcome %s, issue %s): %s: %s",
                      request_id, outcome, number, type(e).__name__, e)

    async def _post(self, request_id: str, title: str, body: str, kind: str) -> dict:
        svc = self._svc
        maybe = False
        try:
            resp = await svc.client.request("POST", f"/repos/{svc.repo}/issues", json={
                "title": title, "body": f"{body}\n\n{_marker(request_id)}", "labels": ["bot-filed", kind]})
            if _valid_created(resp):
                return await self._succeed(request_id, title, resp)
            log.error("github create returned no usable number/url (request %s)", request_id)
            maybe = True
        except GitHubError as e:
            if not e.maybe_applied:
                log.warning("github create failed: status=%s %s", e.status, e)
                self._slots -= 1
                self._failures += 1
                await self._finish(request_id, "failed", None, None)
                return _error("unavailable", f"{_failure_reason(e)} Nothing was filed.")
            log.warning("github create outcome unknown: %s", e)
            maybe = True
        except Exception as e:  # noqa: BLE001 -- unknown state: treat as possibly sent
            log.error("github create unexpected failure: %s: %s", type(e).__name__, e)
            maybe = True
        # Cancellation is not caught above: the row stays `pending`, which still counts.
        try:
            found = await svc.recover(request_id)
        except Exception as e:  # noqa: BLE001
            log.warning("github recovery lookup failed (request %s): %s: %s", request_id, type(e).__name__, e)
            found = None
        if found:
            return await self._succeed(request_id, title, found)
        await self._finish(request_id, "maybe_created", None, None)
        log.error("github issue maybe created, unconfirmed (request %s)", request_id)
        return _error("maybe_created", "The issue may or may not have been created and I couldn't confirm "
                      "it. Do NOT try to file it again; ask the person to check the repository.")

    async def _succeed(self, request_id: str, title: str, resp: dict) -> dict:
        number, url = resp["number"], resp["html_url"]
        self.created += 1
        await self._finish(request_id, "created", number, url)
        log.info("github issue created: user=%s number=%s url=%s", self._user_id, number, url)
        return {"number": number, "url": url, "title": resp.get("title") or title}

    def functions(self) -> list:
        async def github_find_issues(query: str) -> dict:
            """Search the bot's own GitHub repository for issues, open and closed.

            The repository is fixed (the bot's own); you cannot choose it. Use this to check whether
            something is already reported, or when someone asks what issues exist.

            Args:
              query: plain search words, e.g. "balance command".

            Returns:
              {issues: [{number, title, state, url}]} (at most 10), else {error, message}.
            """
            text = " ".join(str(query or "").split())
            if not text:
                return _error("invalid_request", "Give some words to search for.")
            try:
                return {"issues": await self._svc.search(text)}
            except Exception as e:  # noqa: BLE001
                log.warning("github find failed: %s: %s", type(e).__name__, e)
                return _error("unavailable", "I couldn't search GitHub right now.")

        async def github_create_issue(title: str, body: str, kind: str, not_duplicate: bool = False) -> dict:
            """File an issue in the bot's own PUBLIC GitHub repository (fixed; you cannot choose it).

            Call ONLY when someone asks you to file an issue, or accepts your offer to. Everything
            you write is publicly visible: no private information, no chat quotes, no member names.
            The body should give the problem, the wanted behaviour, how to tell it works, and open
            questions. If a previous call returned maybe_created, do NOT call again.

            Args:
              title: short summary of the issue.
              body: the description, in Markdown.
              kind: "bug" or "enhancement".
              not_duplicate: leave false. Set true only after possible_duplicates came back and none
                of the candidates covers this request.

            Returns:
              {number, url, title} on success, else {error, message}: possible_duplicates (+candidates),
              maybe_created, user_limit, daily_limit, turn_limit, private_data, private_source,
              invalid_request, unknown_requester or unavailable.
            """
            try:
                return await self._create(title, body, kind, not_duplicate)
            except Exception as e:  # noqa: BLE001 -- tools never raise into the turn
                log.error("github_create_issue unexpected failure: %s: %s", type(e).__name__, e)
                return _error("unavailable", "I couldn't file the issue.")

        return [github_find_issues, github_create_issue]
