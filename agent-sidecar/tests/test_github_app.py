"""GitHubAppClient: narrowed installation tokens, caching, bounded calls."""
import asyncio
import json
import time

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from src.github_app import GitHubAppClient, GitHubError

APP_ID = "12345"
INSTALL_ID = "777"
PERMS = {"issues": "write"}
TOKEN_PATH = f"/app/installations/{INSTALL_ID}/access_tokens"


@pytest.fixture(scope="module")
def keypair():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption())
    pub = key.public_key()
    return pem, pub


@pytest.fixture
def key_path(tmp_path, keypair):
    p = tmp_path / "key.pem"
    p.write_bytes(keypair[0])
    return str(p)


class Clock:
    def __init__(self, t=1_800_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


def _expiry(clock, secs=3600):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(clock.t + secs))


def make_client(key_path, handler, clock=None, timeout_s=10.0):
    clock = clock or Clock()
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return GitHubAppClient(app_id=APP_ID, installation_id=INSTALL_ID, key_path=key_path,
                           repo="akirasoft1/revenant", permissions=PERMS, http=http,
                           clock=clock, timeout_s=timeout_s), clock


def token_handler(clock, api, tokens=None, counter=None):
    """Mints sequential tokens; `api` handles everything else."""
    def handler(req: httpx.Request):
        if req.url.path == TOKEN_PATH:
            n = len(counter) if counter is not None else 0
            if counter is not None:
                counter.append(req)
            tok = (tokens or ["tok-a", "tok-b", "tok-c"])[min(n, 2)]
            return httpx.Response(201, json={"token": tok, "expires_at": _expiry(clock)})
        return api(req)
    return handler


async def test_token_request_is_narrowed(key_path, keypair):
    clock = Clock()
    seen = []
    handler = token_handler(clock, lambda r: httpx.Response(200, json={"ok": 1}), counter=seen)
    client, _ = make_client(key_path, handler, clock)
    assert await client.request("GET", "/repos/akirasoft1/revenant/issues") == {"ok": 1}
    req = seen[0]
    assert req.method == "POST" and req.url.path == TOKEN_PATH
    assert json.loads(req.content) == {"repositories": ["revenant"], "permissions": {"issues": "write"}}
    assert req.headers["accept"] == "application/vnd.github+json"
    assert req.headers["user-agent"] == "revenant-factory"
    bearer = req.headers["authorization"].removeprefix("Bearer ")
    claims = jwt.decode(bearer, keypair[1], algorithms=["RS256"], options={"verify_iat": False,
                                                                           "verify_exp": False})
    assert claims["iss"] == APP_ID
    assert claims["exp"] - claims["iat"] <= 600
    assert claims["iat"] == int(clock.t) - 60


async def test_api_calls_carry_the_installation_token(key_path):
    clock = Clock()
    seen = []

    def api(req):
        seen.append(req)
        return httpx.Response(200, json=[])
    client, _ = make_client(key_path, token_handler(clock, api), clock)
    await client.request("GET", "/repos/akirasoft1/revenant/issues", params={"state": "open"})
    assert seen[0].headers["authorization"] == "Bearer tok-a"
    assert str(seen[0].url) == "https://api.github.com/repos/akirasoft1/revenant/issues?state=open"


async def test_token_is_cached_until_five_minutes_before_expiry(key_path):
    clock = Clock()
    mints = []
    client, _ = make_client(key_path, token_handler(
        clock, lambda r: httpx.Response(200, json={}), counter=mints), clock)
    await client.request("GET", "/x")
    clock.t += 3600 - 301
    await client.request("GET", "/x")
    assert len(mints) == 1
    clock.t += 2  # now inside the 5 minute margin
    await client.request("GET", "/x")
    assert len(mints) == 2


async def test_concurrent_requests_mint_one_token(key_path):
    clock = Clock()
    mints = []

    async def slow(req):
        if req.url.path == TOKEN_PATH:
            mints.append(req)
            await asyncio.sleep(0.05)
            return httpx.Response(201, json={"token": "t", "expires_at": _expiry(clock)})
        return httpx.Response(200, json={})
    client, _ = make_client(key_path, slow, clock)
    await asyncio.gather(*(client.request("GET", "/x") for _ in range(5)))
    assert len(mints) == 1


async def test_401_refreshes_the_token_once_then_fails(key_path):
    clock = Clock()
    api_calls = []

    def api(req):
        api_calls.append(req.headers["authorization"])
        return httpx.Response(401, json={"message": "Bad credentials"})
    client, _ = make_client(key_path, token_handler(clock, api, counter=[]), clock)
    with pytest.raises(GitHubError) as ei:
        await client.request("GET", "/x")
    assert ei.value.status == 401
    assert api_calls == ["Bearer tok-a", "Bearer tok-b"]


async def test_401_then_success_uses_the_fresh_token(key_path):
    clock = Clock()
    calls = []

    def api(req):
        calls.append(req.headers["authorization"])
        return httpx.Response(401 if len(calls) == 1 else 200, json={"ok": True})
    client, _ = make_client(key_path, token_handler(clock, api, counter=[]), clock)
    assert await client.request("POST", "/x", json={"a": 1}) == {"ok": True}
    assert calls == ["Bearer tok-a", "Bearer tok-b"]


@pytest.mark.parametrize("method,exc,expected", [
    ("POST", httpx.ReadTimeout("slow"), True),
    ("POST", httpx.ConnectError("nope"), False),
    ("POST", httpx.ConnectTimeout("nope"), False),
    ("GET", httpx.ReadTimeout("slow"), False),
])
async def test_transport_failure_maybe_applied(key_path, method, exc, expected):
    clock = Clock()

    def api(req):
        raise exc
    client, _ = make_client(key_path, token_handler(clock, api), clock)
    with pytest.raises(GitHubError) as ei:
        await client.request(method, "/x")
    assert ei.value.maybe_applied is expected
    assert ei.value.status is None


async def test_5xx_on_post_is_maybe_applied_but_not_on_get(key_path):
    clock = Clock()
    client, _ = make_client(key_path, token_handler(
        clock, lambda r: httpx.Response(502, json={"message": "bad gateway"})), clock)
    with pytest.raises(GitHubError) as post:
        await client.request("POST", "/x", json={})
    with pytest.raises(GitHubError) as get:
        await client.request("GET", "/x")
    assert post.value.status == 502 and post.value.maybe_applied is True
    assert get.value.status == 502 and get.value.maybe_applied is False


@pytest.mark.parametrize("method", ["GET", "POST"])
@pytest.mark.parametrize("status", [301, 302, 304, 307])
async def test_3xx_is_an_error_and_is_not_followed(key_path, method, status):
    clock, seen = Clock(), []

    def api(req):
        seen.append(req)
        return httpx.Response(status, json={"number": 1}, headers={"location": "https://api.github.com/moved"})
    client, _ = make_client(key_path, token_handler(clock, api), clock)
    with pytest.raises(GitHubError) as ei:
        await client.request(method, "/x")
    assert ei.value.status == status and ei.value.maybe_applied is False
    assert len(seen) == 1


async def test_4xx_is_definitely_not_applied(key_path):
    clock = Clock()
    client, _ = make_client(key_path, token_handler(
        clock, lambda r: httpx.Response(422, json={"message": "Validation Failed"})), clock)
    with pytest.raises(GitHubError) as ei:
        await client.request("POST", "/x", json={})
    assert ei.value.status == 422 and ei.value.maybe_applied is False
    assert "Validation Failed" in str(ei.value)


async def test_failure_while_minting_is_not_maybe_applied(key_path):
    def handler(req):
        raise httpx.ReadTimeout("slow")
    client, _ = make_client(key_path, handler)
    with pytest.raises(GitHubError) as ei:
        await client.request("POST", "/x", json={})
    assert ei.value.maybe_applied is False


async def test_unreadable_key_is_a_github_error(tmp_path):
    client, _ = make_client(str(tmp_path / "missing.pem"), lambda r: httpx.Response(200))
    with pytest.raises(GitHubError) as ei:
        await client.request("GET", "/x")
    assert ei.value.maybe_applied is False


async def test_total_time_is_bounded_and_post_is_maybe_applied(key_path):
    clock = Clock()

    async def hang(req):
        if req.url.path == TOKEN_PATH:
            return httpx.Response(201, json={"token": "t", "expires_at": _expiry(clock)})
        await asyncio.sleep(30)
    client, _ = make_client(key_path, hang, clock, timeout_s=0.05)
    start = time.monotonic()
    with pytest.raises(GitHubError) as ei:
        await client.request("POST", "/x", json={})
    assert time.monotonic() - start < 1
    assert ei.value.maybe_applied is True


async def test_total_time_bound_while_minting_is_not_maybe_applied(key_path):
    async def hang(req):
        await asyncio.sleep(30)
    client, _ = make_client(key_path, hang, timeout_s=0.05)
    start = time.monotonic()
    with pytest.raises(GitHubError) as ei:
        await client.request("POST", "/x", json={})
    assert time.monotonic() - start < 1
    assert ei.value.maybe_applied is False


async def test_error_text_has_no_token_or_key(key_path, keypair):
    clock = Clock()
    client, _ = make_client(key_path, token_handler(
        clock, lambda r: httpx.Response(500, json={"message": "boom"}), tokens=["SECRET-TOKEN"]), clock)
    with pytest.raises(GitHubError) as ei:
        await client.request("POST", "/x", json={})
    text = str(ei.value) + repr(ei.value)
    assert "SECRET-TOKEN" not in text
    assert "PRIVATE KEY" not in text


async def test_error_text_for_bad_key_has_no_key_material(tmp_path):
    bad = tmp_path / "bad.pem"
    bad.write_text("-----BEGIN PRIVATE KEY-----\nSECRETBODY\n-----END PRIVATE KEY-----\n")
    client, _ = make_client(str(bad), lambda r: httpx.Response(200))
    with pytest.raises(GitHubError) as ei:
        await client.request("GET", "/x")
    assert "SECRETBODY" not in str(ei.value)


@pytest.mark.parametrize("resp", [
    httpx.Response(201, content=b"<html>not json</html>"),
    httpx.Response(201, json=["not", "a", "dict"]),
    httpx.Response(201, json={"expires_at": "2099-01-01T00:00:00Z"}),
    httpx.Response(201, json={"token": 12345}),
])
async def test_malformed_token_response_is_a_github_error(key_path, resp):
    client, _ = make_client(key_path, lambda r: resp)
    with pytest.raises(GitHubError) as ei:
        await client.request("POST", "/repos/akirasoft1/revenant/issues", json={})
    assert ei.value.maybe_applied is False


@pytest.mark.parametrize("method,maybe", [("POST", True), ("GET", False)])
async def test_2xx_with_non_json_body_is_a_github_error(key_path, method, maybe):
    clock = Clock()
    handler = token_handler(clock, lambda r: httpx.Response(201, content=b"<html>oops</html>"))
    client, _ = make_client(key_path, handler, clock)
    with pytest.raises(GitHubError) as ei:
        await client.request(method, "/repos/akirasoft1/revenant/issues")
    assert ei.value.maybe_applied is maybe
