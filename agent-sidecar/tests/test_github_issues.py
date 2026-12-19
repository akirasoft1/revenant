"""GitHub issue tools: every rule holds in code whatever the model passes."""
import asyncio
import logging
import re
from datetime import datetime, timezone

import mongomock
import pytest

from src.github_app import GitHubError
from src.github_issues import (GITHUB_ISSUES_PREAMBLE, GitHubIssues, GitHubIssueTools, IssueLedger)

REPO = "akirasoft1/revenant"
USER = "111111111111111111"[:10]  # numeric, under the 15-digit refusal
OTHER = "2222222222"


class FakeClient:
    """Records calls; `script` maps (method, path) to a response, exception or callable."""

    def __init__(self):
        self.calls = []
        self.script = {}
        self.next_number = 7

    async def request(self, method, path, *, json=None, params=None):
        self.calls.append({"method": method, "path": path, "json": json, "params": params})
        out = self.script.get((method, path))
        if callable(out):
            out = await out(json, params)
        if isinstance(out, BaseException):
            raise out
        if out is not None:
            return out
        if (method, path) == ("GET", "/search/issues"):
            return {"items": []}
        if (method, path) == ("POST", f"/repos/{REPO}/issues"):
            n, self.next_number = self.next_number, self.next_number + 1
            return {"number": n, "html_url": f"https://github.com/{REPO}/issues/{n}", "title": json["title"]}
        return []

    def posts(self):
        return [c for c in self.calls if c["method"] == "POST"]


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


@pytest.fixture
def db():
    return mongomock.MongoClient().discord


def make(db, *, per_user=3, per_day=10, per_turn=1, guides=False, user=USER, client=None, now=None,
         cooldown=30, clock=None):
    client = client or FakeClient()
    ledger = IssueLedger(db, now=now) if now else IssueLedger(db)
    svc = GitHubIssues(client, ledger, repo=REPO, per_user=per_user, per_day=per_day, per_turn=per_turn,
                       guides_cooldown_minutes=cooldown, clock=clock or Clock(0.0))
    tools = GitHubIssueTools(svc, user_id=user, channel_id="chan1", guides_read=lambda: guides)
    find, create = tools.functions()
    return client, svc, tools, find, create


async def file(create, title="Add a balance command", body="Members want it.", kind="enhancement", **kw):
    return await create(title, body, kind, **kw)


def rows(db):
    return list(db.github_posts.find({}))


async def test_create_success_posts_labelled_issue_with_marker(db):
    client, _, tools, _, create = make(db)
    out = await file(create)
    assert out == {"number": 7, "url": f"https://github.com/{REPO}/issues/7", "title": "Add a balance command"}
    (post,) = client.posts()
    assert post["path"] == f"/repos/{REPO}/issues"
    assert post["json"]["labels"] == ["bot-filed", "enhancement"]
    rid = rows(db)[0]["request_id"]
    assert post["json"]["body"].endswith(f"\n\n<!-- revenant-request: {rid} -->")
    row = rows(db)[0]
    assert (row["outcome"], row["number"], row["requester_id"], row["channel_id"]) == ("created", 7, USER, "chan1")
    assert tools.created == 1


async def test_find_searches_scoped_and_drops_other_repos_and_prs(db):
    client, _, _, find, _ = make(db)
    mine = {"number": 1, "title": "a", "state": "open", "html_url": "u1",
            "repository_url": f"https://api.github.com/repos/{REPO}"}
    client.script[("GET", "/search/issues")] = {"items": [
        mine,
        {**mine, "number": 2, "repository_url": "https://api.github.com/repos/other/x"},
        {**mine, "number": 3, "pull_request": {}},
    ] + [{**mine, "number": 10 + i} for i in range(15)]}
    out = await find("repo:other/x balance")
    (call,) = client.calls
    assert call["params"]["q"] == f"repo:{REPO} is:issue repo:other/x balance"
    assert [i["number"] for i in out["issues"]][:2] == [1, 10]
    assert len(out["issues"]) == 10 and set(out["issues"][0]) == {"number", "title", "state", "url"}


async def test_find_failure_is_unavailable(db):
    client, _, _, find, _ = make(db)
    client.script[("GET", "/search/issues")] = GitHubError("boom", status=500)
    assert (await find("x"))["error"] == "unavailable"


ISSUES = ("GET", f"/repos/{REPO}/issues")


def _existing(number, title, state="open", **extra):
    return {"number": number, "title": title, "state": state,
            "html_url": f"https://github.com/{REPO}/issues/{number}", **extra}


async def test_duplicates_block_unless_not_duplicate_is_true(db, caplog):
    caplog.set_level(logging.INFO)
    client, _, _, _, create = make(db)
    client.script[ISSUES] = [_existing(3, "Per-member balance tracking", "closed")]
    out = await file(create, title="Add /balance command")
    assert out["error"] == "possible_duplicates"
    assert out["candidates"] == [{"number": 3, "title": "Per-member balance tracking", "state": "closed",
                                  "url": f"https://github.com/{REPO}/issues/3"}]
    assert client.posts() == [] and rows(db) == []
    lookup = client.calls[0]
    assert lookup["path"] == f"/repos/{REPO}/issues"
    assert lookup["params"] == {"state": "all", "sort": "created", "direction": "desc", "per_page": 100}
    assert any("code=possible_duplicates" in m and f"user={USER}" in m and "[3]" in m for m in caplog.messages)
    assert "number" in await file(create, title="Add /balance command", not_duplicate=True)
    assert len(client.posts()) == 1


@pytest.mark.parametrize("value", ["false", "true", 1, "yes", None])
async def test_only_literal_true_skips_the_duplicate_check(db, value):
    client, _, _, _, create = make(db)
    client.script[ISSUES] = [_existing(3, "Per-member balance tracking")]
    out = await file(create, title="Add /balance command", not_duplicate=value)
    assert out["error"] == "possible_duplicates" and client.posts() == []


async def test_unrelated_titles_and_pull_requests_are_not_candidates(db):
    client, _, _, _, create = make(db)
    client.script[ISSUES] = [_existing(1, "Voice sidecar restarts nightly"),
                             _existing(2, "Add /balance command", pull_request={})]
    assert "number" in await file(create, title="Add /balance command")


@pytest.mark.parametrize("title", ["balance author:nobody tracking", "balance repo:other/x tracking -label:bug"])
async def test_search_syntax_in_title_changes_nothing(db, title):
    client, _, _, _, create = make(db)
    client.script[ISSUES] = [_existing(3, "Per-member balance tracking")]
    out = await file(create, title=title)
    assert out["error"] == "possible_duplicates"
    assert not [c for c in client.calls if c["path"] == "/search/issues"]


async def test_duplicate_lookup_failure_blocks_post_and_keeps_slot(db):
    client, _, tools, _, create = make(db)
    for bad in (GitHubError("down"), {"not": "a list"}):
        client.script[ISSUES] = bad
        assert (await file(create))["error"] == "unavailable"
    assert client.posts() == [] and rows(db) == [] and tools.created == 0


@pytest.mark.parametrize("kwargs,code", [
    ({"kind": "question"}, "invalid_request"),
    ({"title": "  "}, "invalid_request"),
    ({"body": ""}, "invalid_request"),
    ({"title": "x" * 257}, "invalid_request"),
    ({"body": "x" * 60001}, "invalid_request"),
    ({"body": "id 123456789012345 here"}, "private_data"),
    ({"title": "id 123456789012345"}, "private_data"),
])
async def test_local_refusals_make_no_github_call(db, kwargs, code):
    client, _, tools, _, create = make(db)
    out = await file(create, **kwargs)
    assert out["error"] == code
    assert client.calls == [] and rows(db) == [] and tools.created == 0


async def test_fourteen_digits_is_allowed(db):
    _, _, _, _, create = make(db)
    assert "number" in await file(create, body="n=12345678901234")


async def test_private_source_refused(db):
    client, _, _, _, create = make(db, guides=True)
    assert (await file(create))["error"] == "private_source"
    assert client.calls == []


def _tools_in(svc, channel):
    return GitHubIssueTools(svc, user_id=USER, channel_id=channel, guides_read=lambda: False).functions()[1]


async def test_guides_cooldown_covers_the_channel_then_expires(db):
    clock = Clock(1000.0)
    client, svc, _, _, _ = make(db, clock=clock)
    svc.note_guides_read("chan1")
    clock.t += 60
    out = await file(_tools_in(svc, "chan1"))
    assert out["error"] == "private_source" and "29 minutes" in out["message"]
    assert client.calls == []
    assert "number" in await file(_tools_in(svc, "chan2"))
    clock.t = 1000.0 + 30 * 60 - 1
    assert "1 minute." in (await file(_tools_in(svc, "chan1")))["message"]
    clock.t = 1000.0 + 30 * 60
    assert "number" in await file(_tools_in(svc, "chan1"))


async def test_guides_cooldown_restarts_on_a_later_call_and_drops_expired_channels(db):
    clock = Clock(0.0)
    _, svc, _, _, _ = make(db, clock=clock)
    svc.note_guides_read("chan1")
    svc.note_guides_read("old")
    clock.t = 20 * 60
    svc.note_guides_read("chan1")
    clock.t = 40 * 60
    assert (await file(_tools_in(svc, "chan1")))["error"] == "private_source"
    svc.note_guides_read("new")
    assert set(svc._guides_read_at) == {"chan1", "new"}


async def test_guides_cooldown_unknown_channel_shares_one_key(db):
    _, svc, _, _, _ = make(db)
    svc.note_guides_read("")
    assert (await file(_tools_in(svc, None)))["error"] == "private_source"


async def test_guides_cooldown_zero_keeps_only_the_same_turn_rule(db):
    _, svc, _, _, create = make(db, cooldown=0, guides=True)
    svc.note_guides_read("chan1")
    assert svc._guides_read_at == {}
    assert (await file(create))["error"] == "private_source"
    assert "number" in await file(_tools_in(svc, "chan1"))


@pytest.mark.parametrize("user", ["", "  ", "abc", "12a"])
async def test_unknown_requester(db, user):
    client, _, _, _, create = make(db, user=user)
    assert (await file(create))["error"] == "unknown_requester"
    assert client.calls == []


async def test_turn_limit_after_one_creation_without_github_call(db):
    client, _, _, _, create = make(db)
    await file(create)
    calls = len(client.calls)
    out = await file(create, title="Another")
    assert out["error"] == "turn_limit" and "already" not in out["message"]
    assert len(client.calls) == calls


async def test_turn_limit_zero_refuses_first(db):
    client, _, _, _, create = make(db, per_turn=0)
    out = await file(create)
    assert out["error"] == "turn_limit" and "already" not in out["message"]
    assert client.calls == []


async def test_parallel_calls_in_one_turn_post_once(db):
    client, _, _, _, create = make(db)
    arrived = 0
    both = asyncio.Event()

    async def duplicate_lookup(json, params):
        # Hold each call here until both have passed the early turn check, so
        # only the re-check after the lookup can stop the second one.
        nonlocal arrived
        arrived += 1
        if arrived == 2:
            both.set()
        await both.wait()
        return []

    client.script[ISSUES] = duplicate_lookup
    a, b = await asyncio.gather(file(create, title="One"), file(create, title="Two"))
    errors = [x for x in (a, b) if "error" in x]
    assert len(errors) == 1 and errors[0]["error"] == "turn_limit"
    assert "already" not in errors[0]["message"]
    assert len(client.posts()) == 1


async def test_parallel_turn_limit_message_after_first_fails(db):
    client, _, _, _, create = make(db)
    client.script[("POST", f"/repos/{REPO}/issues")] = GitHubError("x", status=422)
    both = asyncio.Event()
    arrived = 0

    async def lookup(json, params):
        nonlocal arrived
        arrived += 1
        if arrived == 2:
            both.set()
        await both.wait()
        return []

    client.script[ISSUES] = lookup
    a, b = await asyncio.gather(file(create, title="One"), file(create, title="Two"))
    assert "already been filed" not in a.get("message", "") + b.get("message", "")


async def test_definite_failure_frees_turn_and_daily_slot(db):
    client, _, tools, _, create = make(db, per_day=1)
    client.script[("POST", f"/repos/{REPO}/issues")] = GitHubError("nope", status=422)
    out = await file(create)
    assert out["error"] == "unavailable" and "Nothing was filed" in out["message"]
    assert rows(db)[0]["outcome"] == "failed" and tools.created == 0
    client.script.clear()
    assert "number" in await file(create)  # same turn, same day: slot is free again


async def test_definite_failures_are_capped_at_two_per_turn(db):
    client, svc, _, _, create = make(db)
    client.script[("POST", f"/repos/{REPO}/issues")] = GitHubError("nope", status=422)
    await file(create, kind="question")  # refused before any POST: not a failure
    for _ in range(2):
        assert (await file(create))["error"] == "unavailable"
    calls = len(client.calls)
    client.script.clear()
    out = await file(create)
    assert out["error"] == "turn_limit" and "nothing was filed" in out["message"].lower()
    assert len(client.calls) == calls
    assert "number" in await file(_tools_in(svc, "chan1"))  # the next turn starts fresh


async def test_failure_cap_is_rechecked_after_the_duplicate_lookup(db):
    client, _, _, _, create = make(db)
    client.script[("POST", f"/repos/{REPO}/issues")] = GitHubError("nope", status=422)
    waiting, go = asyncio.Event(), asyncio.Event()

    async def slow_lookup(json, params):
        waiting.set()
        await go.wait()
        return []

    client.script[ISSUES] = slow_lookup
    late = asyncio.create_task(file(create))
    await waiting.wait()
    client.script[ISSUES] = []
    await file(create)
    await file(create)
    go.set()
    assert (await late)["error"] == "turn_limit" and len(client.posts()) == 2


@pytest.mark.parametrize("status", [301, 401, 403, 404, 410, 422])
async def test_definite_statuses_are_failed_rows(db, status):
    client, _, _, _, create = make(db)
    client.script[("POST", f"/repos/{REPO}/issues")] = GitHubError("x", status=status)
    assert (await file(create))["error"] == "unavailable"
    assert rows(db)[0]["outcome"] == "failed"


@pytest.mark.parametrize("text", [
    "ping @someone now", "ask @org/team", "hey @here",
    "x &#64;someone", "x &#064;someone", "x &#x40;someone", "x &#X040;someone", "x &commat;someone",
    "x &#64someone", "x @&#115;omeone", "x @&#x73;omeone"])
async def test_mentions_neutralised_in_title_and_body(db, text):
    client, _, _, _, create = make(db)
    await file(create, title=text, body=text)
    sent = client.posts()[0]["json"]
    assert "@\u200b" in sent["title"] and "@\u200b" in sent["body"]
    both = sent["title"] + sent["body"]
    assert not re.search(r"@(?=[\w&])", both)
    assert not re.search(r"&#0*64|&#[xX]0*40|&commat", both)


ZW = "\u200b"
OWN = f"https://github.com/{REPO}"


@pytest.mark.parametrize("text,sent", [
    ("see other/repo#12 now", f"see other/repo#{ZW}12 now"),
    ("see other#12", f"see other#{ZW}12"),
    (r"see other/repo\#12", f"see other/repo\\#{ZW}12"),
    ("see other/repo&#35;12", f"see other/repo&{ZW}#{ZW}35;12"),
    ("see other/repo&num;12", f"see other/repo&{ZW}num;12"),
    ("see other&#47;repo#12", f"see other&{ZW}#{ZW}47;repo#{ZW}12"),
    ("see other/repo#&#49;2", f"see other/repo#&{ZW}#{ZW}49;2"),
    ("see other/repo@0a1b2c3", f"see other/repo@{ZW}0a1b2c3"),
    ("https://github.com/other/repo/issues/1", f"https://github{ZW}.com/other/repo/issues/1"),
    ("http://github.com/other/repo/pull/1#discussion_r1", f"http://github{ZW}.com/other/repo/pull/1#discussion_r1"),
    ("https://www.github.com/other/repo/commit/0a1b", f"https://www.github{ZW}.com/other/repo/commit/0a1b"),
    ("HTTPS://GitHub.COM/Other/Repo/discussions/4", f"HTTPS://GitHub{ZW}.COM/Other/Repo/discussions/4"),
    ("www.github.com/other/repo/issues/1", f"www.github{ZW}.com/other/repo/issues/1"),
    ("[x](https://github.com/other/repo/issues/1)", f"[x](https://github{ZW}.com/other/repo/issues/1)"),
    (r"[x](https://github\.com/other/repo/issues/1)", f"[x](https://github{ZW}\\.com/other/repo/issues/1)"),
    ("[x](https://github%2Ecom/other/repo/issues/1)", f"[x](https://github{ZW}%2Ecom/other/repo/issues/1)"),
    # names that only start like ours, and ways out of our repo's path
    (f"{OWN}-fork/issues/1", f"https://github{ZW}.com/{REPO}-fork/issues/1"),
    (f"{OWN}.x/issues/1", f"https://github{ZW}.com/{REPO}.x/issues/1"),
    (f"{OWN}/../../other/repo/issues/1", f"https://github{ZW}.com/{REPO}/../../other/repo/issues/1"),
    (f"{OWN},https://github.com/other/repo/issues/1",
     f"https://github{ZW}.com/{REPO},https://github{ZW}.com/other/repo/issues/1"),
])
async def test_references_to_other_repos_are_broken_in_title_and_body(db, text, sent):
    client, _, _, _, create = make(db)
    await file(create, title=text, body=text)
    post = client.posts()[0]["json"]
    assert post["title"] == sent
    assert post["body"].split("\n\n<!--")[0] == sent


@pytest.mark.parametrize("text", [
    "#12", "Follow-up to #12, #13,#14 and (#15) [#16] **#17**", "## Problem\n\n### Detail\nC# and F#",
    f"{OWN}/issues/12#issuecomment-99", f"see {OWN}.", f"[us]({OWN}/pull/3)", f"{OWN}/compare/main...dev",
    f"https://www.github.com/{REPO.upper()}/commit/0a1b", "https://example.com/a?b=1&c=2#install",
    "salt & pepper"])
async def test_own_references_and_ordinary_text_are_untouched(db, text):
    client, _, _, _, create = make(db)
    await file(create, body=text)
    assert client.posts()[0]["json"]["body"].split("\n\n<!--")[0] == text


async def test_user_limit_on_fourth_and_daily_on_eleventh(db):
    client, svc, _, _, _ = make(db)

    async def one(user, n):
        tools = GitHubIssueTools(svc, user_id=user, channel_id="c", guides_read=lambda: False)
        return await tools.functions()[1](f"t{n}", "b", "bug")

    for n in range(3):
        assert "number" in await one(USER, n)
    assert (await one(USER, 3))["error"] == "user_limit"
    others = [str(3000000000 + i) for i in range(10)]
    for i, u in enumerate(others[:7]):
        assert "number" in await one(u, i)
    assert (await one(others[7], 99))["error"] == "daily_limit"
    assert len(client.posts()) == 10


async def test_limits_reset_at_utc_midnight(db):
    clock = Clock(datetime(2026, 12, 18, 23, 59, tzinfo=timezone.utc))
    client, svc, _, _, _ = make(db, per_user=1, now=clock)

    async def one(n):
        t = GitHubIssueTools(svc, user_id=USER, channel_id="c", guides_read=lambda: False)
        return await t.functions()[1](f"t{n}", "b", "bug")

    assert "number" in await one(1)
    assert (await one(2))["error"] == "user_limit"
    clock.t = datetime(2026, 12, 19, 0, 1, tzinfo=timezone.utc)
    assert "number" in await one(3)


async def test_maybe_created_and_pending_count_failed_does_not(db):
    _, svc, _, _, _ = make(db, per_user=1)
    for outcome in ("maybe_created", "pending"):
        db.github_posts.delete_many({})
        await svc.ledger.reserve(request_id="r", user_id=USER, channel_id="c", title="t", per_user=5, per_day=5)
        await svc.ledger.finish("r", outcome=outcome, number=None, url=None)
        assert await svc.ledger.reserve(request_id="r2", user_id=USER, channel_id="c", title="t",
                                        per_user=1, per_day=5) == "user_limit"
    db.github_posts.delete_many({})
    await svc.ledger.reserve(request_id="r", user_id=USER, channel_id="c", title="t", per_user=5, per_day=5)
    await svc.ledger.finish("r", outcome="failed", number=None, url=None)
    assert await svc.ledger.reserve(request_id="r2", user_id=USER, channel_id="c", title="t",
                                    per_user=1, per_day=5) is None


async def test_limit_zero_refuses_first(db):
    client, _, _, _, create = make(db, per_user=0)
    assert (await file(create))["error"] == "user_limit"
    assert client.posts() == []
    client, _, _, _, create = make(mongomock.MongoClient().discord, per_day=0)
    assert (await file(create))["error"] == "daily_limit"


async def test_two_concurrent_creates_with_one_slot_left_post_once(db):
    client, svc, _, _, _ = make(db, per_user=1)

    async def one(n):
        t = GitHubIssueTools(svc, user_id=USER, channel_id="c", guides_read=lambda: False)
        return await t.functions()[1](f"t{n}", "b", "bug")

    a, b = await asyncio.gather(one(1), one(2))
    assert sorted(["error" in a, "error" in b]) == [False, True]
    assert len(client.posts()) == 1


class BrokenColl:
    def __init__(self, real, fail):
        self._real, self._fail = real, fail

    def __getattr__(self, name):
        if name in self._fail:
            def boom(*a, **k):
                raise RuntimeError("mongo down")
            return boom
        return getattr(self._real, name)


class BrokenDb:
    def __init__(self, db, fail):
        self.github_posts = BrokenColl(db.github_posts, fail)


async def test_mongo_error_in_reserve_means_unavailable_and_no_post(db):
    client, _, tools, _, create = make(BrokenDb(db, {"count_documents"}))
    assert (await file(create))["error"] == "unavailable"
    assert client.posts() == [] and tools.created == 0


async def test_mongo_error_in_finish_still_returns_issue_and_logs_error(db, caplog):
    client, _, _, _, create = make(BrokenDb(db, {"update_one"}))
    with caplog.at_level(logging.ERROR):
        out = await file(create)
    assert out["number"] == 7
    assert any(r.levelno == logging.ERROR for r in caplog.records)


def _issue(body_suffix, number=40, **extra):
    return {"number": number, "html_url": f"https://github.com/{REPO}/issues/{number}",
            "title": "t", "body": f"text\n\n{body_suffix}", **extra}


async def test_maybe_applied_recovers_by_exact_marker(db):
    client, _, _, _, create = make(db)
    client.script[("POST", f"/repos/{REPO}/issues")] = GitHubError("timeout", maybe_applied=True)

    async def listing(json, params):
        if params["per_page"] == 100:
            return []
        rid = rows(db)[0]["request_id"]
        return [_issue("<!-- revenant-request: other -->", 41),
                _issue(f"<!-- revenant-request: {rid}x -->", 42),
                _issue(f"<!-- revenant-request: {rid} -->", 43)]

    client.script[("GET", f"/repos/{REPO}/issues")] = listing
    out = await file(create)
    assert out["number"] == 43 and out["url"].endswith("/43")
    lookup = [c for c in client.calls if c["path"] == f"/repos/{REPO}/issues" and c["method"] == "GET"][-1]
    assert lookup["params"] == {"state": "all", "sort": "created", "direction": "desc", "per_page": 30}
    assert rows(db)[0]["outcome"] == "created" and rows(db)[0]["number"] == 43


def _after_dup_check(lookup):
    async def script(json, params):
        if params["per_page"] == 100:
            return []
        if isinstance(lookup, BaseException):
            raise lookup
        return lookup
    return script


@pytest.mark.parametrize("lookup", [[], GitHubError("down")])
async def test_maybe_applied_unrecovered_is_maybe_created(db, lookup):
    client, _, tools, _, create = make(db)
    client.script[("POST", f"/repos/{REPO}/issues")] = GitHubError("timeout", maybe_applied=True)
    client.script[("GET", f"/repos/{REPO}/issues")] = _after_dup_check(lookup)
    out = await file(create)
    assert out["error"] == "maybe_created" and "not" in out["message"].lower()
    assert rows(db)[0]["outcome"] == "maybe_created"
    # not confirmed, so not counted as created, but the turn's slot stays taken
    assert tools.created == 0
    assert (await file(create, title="Another request entirely"))["error"] == "turn_limit"


async def test_response_without_number_or_url_is_recovered_never_invented(db):
    client, _, _, _, create = make(db)
    client.script[("POST", f"/repos/{REPO}/issues")] = {"title": "x"}
    out = await file(create)
    assert out["error"] == "maybe_created"
    assert rows(db)[0]["outcome"] == "maybe_created"


async def test_cancel_after_post_leaves_row_pending(db):
    client, _, _, _, create = make(db)
    started = asyncio.Event()

    async def hang(json, params):
        started.set()
        await asyncio.sleep(60)

    client.script[("POST", f"/repos/{REPO}/issues")] = hang
    task = asyncio.create_task(file(create))
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert rows(db)[0]["outcome"] == "pending"


def test_preamble_content():
    for word in ("github_find_issues", "github_create_issue", "only when", "public",
                 "maybe_created", "possible_duplicates"):
        assert word in GITHUB_ISSUES_PREAMBLE


def test_from_config_off_without_flag_or_app(db):
    class C:
        github_issues_enabled = False
        github_app_id = "1"
        github_app_installation_id = "2"
    assert GitHubIssues.from_config(C(), db) is None


class _Cfg:
    github_issues_enabled = True
    github_app_id = "1"
    github_app_installation_id = "2"
    github_app_private_key_path = "/nonexistent/key.pem"
    github_repo = "owner/configured"
    github_issues_per_user_per_day = 4
    github_issues_per_day = 11
    github_issues_per_turn = 2
    github_issues_guides_cooldown_minutes = 45


def test_from_config_builds_a_write_issues_client_and_passes_the_limits(db, monkeypatch, tmp_path, caplog):
    built = []
    monkeypatch.setattr("src.github_issues.GitHubAppClient", lambda **kw: built.append(kw) or "client")
    key = tmp_path / "key.pem"
    key.write_text("k")
    cfg = _Cfg()
    cfg.github_app_private_key_path = str(key)
    svc = GitHubIssues.from_config(cfg, db)
    assert built == [{"app_id": "1", "installation_id": "2", "key_path": str(key),
                      "repo": "owner/configured", "permissions": {"issues": "write"}}]
    assert svc.client == "client" and svc.repo == "owner/configured"
    assert (svc.per_user, svc.per_day, svc.per_turn, svc.guides_cooldown_minutes) == (4, 11, 2, 45)
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


def test_from_config_logs_an_unreadable_key_and_carries_on(db, caplog):
    assert GitHubIssues.from_config(_Cfg(), db) is not None
    assert [r for r in caplog.records if r.levelno == logging.ERROR and "/nonexistent/key.pem" in r.getMessage()]


def test_preamble_says_filing_is_not_building():
    # Issue #144: the reply said "`/balance set` saves your aUEC" about a command
    # that had only been requested.
    text = " ".join(GITHUB_ISSUES_PREAMBLE.split())
    assert "An issue is a request, not a change" in text
    assert "does not exist yet" in text
    assert "present tense" in text
