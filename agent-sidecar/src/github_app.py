"""GitHub App client for the agent's issue tools (software factory stage 1).

Authenticates as an installed GitHub App: a short-lived RS256 JWT signed with
the app's private key is exchanged for an installation token, which is
narrowed to one repo and the permissions the caller asks for (so a leaked
token can do no more than file issues). Tokens are cached until 5 minutes
before expiry, single-flight like hangar_edit.IdTokenProvider. The key file is
read at mint time, so a rotated Secret takes effect without a restart.

`request` never leaks a token or key into an error, and one call (minting
included) is bounded by `timeout_s`. `GitHubError.maybe_applied` tells the
caller whether a write may have landed anyway (request sent, answer lost), so
it checks before retrying instead of filing a duplicate issue.
"""
import asyncio
import logging
import time
from datetime import datetime
from typing import Any, Callable

import httpx
import jwt

log = logging.getLogger(__name__)

API_BASE = "https://api.github.com"
_TOKEN_REFRESH_MARGIN_S = 300.0
_JWT_BACKDATE_S = 60  # tolerate clock skew between us and GitHub
_JWT_LIFETIME_S = 540  # GitHub's cap is 600
_HEADERS = {"Accept": "application/vnd.github+json", "User-Agent": "revenant-factory"}


class GitHubError(Exception):
    """A GitHub call failed. `status` is None when there was no response;
    `maybe_applied` is True when a write may have taken effect anyway."""

    def __init__(self, message: str, *, status: int | None = None, maybe_applied: bool = False) -> None:
        super().__init__(message)
        self.status = status
        self.maybe_applied = maybe_applied


def _api_message(resp: httpx.Response) -> str:
    try:
        body = resp.json()
        if isinstance(body, dict) and body.get("message"):
            return str(body["message"])
    except ValueError:
        pass
    return resp.reason_phrase or "error"


class GitHubAppClient:
    def __init__(self, *, app_id: str, installation_id: str, key_path: str, repo: str,
                 permissions: dict, http: httpx.AsyncClient | None = None,
                 clock: Callable[[], float] = time.time, timeout_s: float = 10.0) -> None:
        self._app_id = str(app_id)
        self._installation_id = str(installation_id)
        self._key_path = key_path
        self._repo_name = repo.split("/", 1)[-1]
        self._permissions = permissions
        self._http = http or httpx.AsyncClient(timeout=httpx.Timeout(timeout_s))
        self._clock = clock
        self._timeout_s = timeout_s
        self._token: str | None = None
        self._expires_at = 0.0
        self._refresh: asyncio.Future | None = None

    def _fresh(self) -> bool:
        return self._token is not None and self._expires_at - self._clock() > _TOKEN_REFRESH_MARGIN_S

    def _app_jwt(self) -> str:
        now = int(self._clock())
        with open(self._key_path, "rb") as f:
            key = f.read()
        return jwt.encode({"iat": now - _JWT_BACKDATE_S, "exp": now - _JWT_BACKDATE_S + _JWT_LIFETIME_S,
                           "iss": self._app_id}, key, algorithm="RS256")

    async def _do_mint(self) -> str:
        try:
            app_jwt = self._app_jwt()
        except Exception as e:  # noqa: BLE001 -- exception text could echo key material
            raise GitHubError(f"could not sign a GitHub App JWT from {self._key_path}: "
                              f"{type(e).__name__}") from None
        try:
            resp = await self._http.post(
                f"{API_BASE}/app/installations/{self._installation_id}/access_tokens",
                headers={**_HEADERS, "Authorization": f"Bearer {app_jwt}"},
                json={"repositories": [self._repo_name], "permissions": self._permissions})
        except httpx.HTTPError as e:
            raise GitHubError(f"GitHub token request failed: {type(e).__name__}") from None
        if resp.status_code != 201:
            raise GitHubError(f"GitHub token request failed: HTTP {resp.status_code}: {_api_message(resp)}",
                              status=resp.status_code)
        try:
            body = resp.json()
            token = body["token"]
            if not isinstance(token, str) or not token:
                raise TypeError("token is not a string")
        except (ValueError, KeyError, TypeError):
            raise GitHubError("GitHub token response was malformed") from None
        try:
            expires_at = datetime.fromisoformat(body["expires_at"]).timestamp()
        except (KeyError, ValueError, TypeError):
            expires_at = self._clock() + 3600
        self._token, self._expires_at = token, expires_at
        return self._token

    async def _token_value(self) -> str:
        if self._fresh():
            return self._token  # type: ignore[return-value]
        # Single-flight; shield() so one caller's timeout abandons its wait,
        # not the mint the others share.
        if self._refresh is None or self._refresh.done():
            self._refresh = asyncio.ensure_future(self._do_mint())
        return await asyncio.shield(self._refresh)

    async def request(self, method: str, path: str, *, json: dict | None = None,
                      params: dict | None = None) -> Any:
        """Call the GitHub API with a narrowed installation token. Raises GitHubError."""
        sent = False
        method = method.upper()

        async def attempt() -> Any:
            nonlocal sent
            for retried in (False, True):
                token = await self._token_value()
                sent = True
                resp = await self._http.request(
                    method, f"{API_BASE}{path}", json=json, params=params,
                    headers={**_HEADERS, "Authorization": f"Bearer {token}"})
                if resp.status_code == 401 and not retried:
                    self._token = None  # revoked or expired early: mint once more
                    continue
                return resp
            raise AssertionError("unreachable")

        try:
            async with asyncio.timeout(self._timeout_s):
                resp = await attempt()
        except GitHubError:
            raise
        except TimeoutError:
            raise GitHubError(f"GitHub {method} {path} timed out after {self._timeout_s}s",
                              maybe_applied=sent and method != "GET") from None
        except httpx.HTTPError as e:
            # Never reached the server => cannot have been applied.
            unsent = isinstance(e, (httpx.ConnectError, httpx.ConnectTimeout))
            raise GitHubError(f"GitHub {method} {path} failed: {type(e).__name__}",
                              maybe_applied=method != "GET" and not unsent) from None
        if resp.status_code >= 300:  # a redirect is not followed, so nothing was done
            raise GitHubError(f"GitHub {method} {path} failed: HTTP {resp.status_code}: {_api_message(resp)}",
                              status=resp.status_code,
                              maybe_applied=method != "GET" and resp.status_code >= 500)
        if not resp.content:
            return None
        try:
            return resp.json()
        except ValueError:
            # A 2xx means a write landed even though we can't read the answer.
            raise GitHubError(f"GitHub {method} {path} answered HTTP {resp.status_code} with a non-JSON body",
                              status=resp.status_code, maybe_applied=method != "GET") from None
