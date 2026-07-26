"""Thin, typed client for the subset of the Reddit Data API this project uses.

Ref: https://github.com/reddit-archive/reddit/wiki/API and
https://github.com/reddit-archive/reddit/wiki/OAuth2 (archived community
wiki — best-effort, not official current docs; verify against
https://developers.reddit.com if behavior seems off). See
docs/reddit-api-usage.md for open questions/assumptions.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Protocol

import httpx

from .config import Settings
from .models import (
    ListingPage,
    MalformedRecordError,
    RedditItem,
    Subreddit,
    VoteState,
    parse_reddit_item,
    parse_subreddit,
)

logger = logging.getLogger(__name__)

BASE_URL = "https://oauth.reddit.com"


class RedditAPIError(RuntimeError):
    """Base exception for Reddit API errors."""


class AuthenticationError(RedditAPIError):
    """401 — the access token is missing/invalid/expired."""


class AuthorizationError(RedditAPIError):
    """403 — the token is valid but lacks the required scope, or access is forbidden."""


class RateLimitError(RedditAPIError):
    """429 — rate limited. `retry_after` is seconds to wait, if known."""

    def __init__(self, message: str, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class TransportError(RedditAPIError):
    """Network-level failure (connection error, timeout, etc.)."""


class MalformedResponseError(RedditAPIError):
    """The response body wasn't a valid/expected Listing envelope."""


@dataclass
class RateLimitInfo:
    used: float | None
    remaining: float | None
    reset_seconds: float | None


class TokenProvider(Protocol):
    def __call__(self) -> str:
        """Return a valid access token, refreshing if necessary."""
        ...


class RedditClient:
    """Wraps an httpx.Client configured for oauth.reddit.com.

    `token_provider` is called before every request to obtain a fresh access
    token (it's expected to internally call oauth.ensure_valid_token or
    equivalent) — this keeps the client testable without a real token store.
    """

    def __init__(
        self,
        settings: Settings,
        token_provider: TokenProvider,
        *,
        client: httpx.Client | None = None,
    ) -> None:
        self._settings = settings
        self._token_provider = token_provider
        self._client = client or httpx.Client(base_url=BASE_URL, timeout=30.0)
        self.last_rate_limit_info: RateLimitInfo | None = None

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> RedditClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _request(self, method: str, path: str, params: dict[str, Any] | None = None) -> Any:
        access_token = self._token_provider()
        merged_params = dict(params or {})
        merged_params["raw_json"] = 1

        headers = {
            "Authorization": f"bearer {access_token}",
            "User-Agent": self._settings.user_agent,
        }

        try:
            resp = self._client.request(method, path, params=merged_params, headers=headers)
        except httpx.HTTPError as exc:
            raise TransportError(f"Network error calling {path}: {exc}") from exc

        self.last_rate_limit_info = _parse_rate_limit_headers(resp.headers)

        if resp.status_code == 401:
            raise AuthenticationError(f"Not authenticated calling {path} (401)")
        if resp.status_code == 403:
            raise AuthorizationError(f"Forbidden calling {path} (403) — check granted scopes")
        if resp.status_code == 429:
            retry_after = _parse_retry_after(resp)
            raise RateLimitError(f"Rate limited calling {path} (429)", retry_after=retry_after)
        if resp.status_code >= 500:
            raise TransportError(f"Reddit server error calling {path}: {resp.status_code}")
        if resp.status_code >= 400:
            raise RedditAPIError(
                f"Unexpected HTTP {resp.status_code} calling {path}: {resp.text[:200]}"
            )

        try:
            return resp.json()
        except ValueError as exc:
            raise MalformedResponseError(f"Non-JSON response from {path}") from exc

    def _parse_listing(
        self,
        payload: Any,
        *,
        is_saved: bool = False,
        vote_state: VoteState | None = None,
        is_subreddit: bool = False,
    ) -> ListingPage[Any]:
        if not isinstance(payload, dict) or payload.get("kind") != "Listing":
            raise MalformedResponseError("Expected a Reddit Listing envelope")
        data = payload.get("data") or {}
        children = data.get("children") or []

        items: list[Any] = []
        for child in children:
            try:
                if is_subreddit:
                    items.append(parse_subreddit(child))
                else:
                    items.append(parse_reddit_item(child, is_saved=is_saved, vote_state=vote_state))
            except MalformedRecordError as exc:
                logger.warning("Skipping malformed listing child: %s", exc)
                continue

        return ListingPage(items=items, after=data.get("after"), before=data.get("before"))

    # -- identity ---------------------------------------------------------

    def get_current_user(self) -> dict[str, Any]:
        """GET /api/v1/me — requires `identity` scope."""
        result = self._request("GET", "/api/v1/me")
        if not isinstance(result, dict):
            raise MalformedResponseError("Unexpected /api/v1/me response shape")
        return result

    # -- saved / upvoted ----------------------------------------------------

    def get_saved(
        self, username: str, after: str | None = None, limit: int = 100
    ) -> ListingPage[RedditItem]:
        """GET /user/{username}/saved — requires `history` scope."""
        params: dict[str, Any] = {"limit": limit}
        if after:
            params["after"] = after
        payload = self._request("GET", f"/user/{username}/saved", params)
        return self._parse_listing(payload, is_saved=True)

    def get_upvoted(
        self, username: str, after: str | None = None, limit: int = 100
    ) -> ListingPage[RedditItem]:
        """GET /user/{username}/upvoted — requires `history` scope, self only."""
        params: dict[str, Any] = {"limit": limit}
        if after:
            params["after"] = after
        payload = self._request("GET", f"/user/{username}/upvoted", params)
        return self._parse_listing(payload, vote_state=VoteState.UP)

    # -- subscriptions ------------------------------------------------------

    def get_subscribed_subreddits(
        self, after: str | None = None, limit: int = 100
    ) -> ListingPage[Subreddit]:
        """GET /subreddits/mine/subscriber — requires `mysubreddits` scope."""
        params: dict[str, Any] = {"limit": limit}
        if after:
            params["after"] = after
        payload = self._request("GET", "/subreddits/mine/subscriber", params)
        return self._parse_listing(payload, is_subreddit=True)

    # -- public search --------------------------------------------------------

    def search_posts(
        self,
        query: str,
        subreddit: str | None = None,
        sort: str | None = None,
        time_filter: str | None = None,
        after: str | None = None,
        limit: int = 25,
    ) -> ListingPage[RedditItem]:
        """GET /search or /r/{subreddit}/search — requires `read` scope."""
        params: dict[str, Any] = {"q": query, "limit": limit}
        if sort:
            params["sort"] = sort
        if time_filter:
            params["t"] = time_filter
        if after:
            params["after"] = after

        if subreddit:
            params["restrict_sr"] = 1
            path = f"/r/{subreddit}/search"
        else:
            path = "/search"

        payload = self._request("GET", path, params)
        return self._parse_listing(payload)

    def search_subreddits(
        self, query: str, after: str | None = None, limit: int = 25
    ) -> ListingPage[Subreddit]:
        """GET /subreddits/search — requires `read` scope."""
        params: dict[str, Any] = {"q": query, "limit": limit}
        if after:
            params["after"] = after
        payload = self._request("GET", "/subreddits/search", params)
        return self._parse_listing(payload, is_subreddit=True)


def _parse_rate_limit_headers(headers: httpx.Headers) -> RateLimitInfo:
    def _f(name: str) -> float | None:
        value = headers.get(name)
        if value is None:
            return None
        try:
            return float(value)
        except ValueError:
            return None

    return RateLimitInfo(
        used=_f("x-ratelimit-used"),
        remaining=_f("x-ratelimit-remaining"),
        reset_seconds=_f("x-ratelimit-reset"),
    )


def _parse_retry_after(resp: httpx.Response) -> float | None:
    header = resp.headers.get("retry-after")
    if header is not None:
        try:
            return float(header)
        except ValueError:
            pass
    try:
        body = resp.json()
        if isinstance(body, dict) and "retry_after" in body:
            return float(body["retry_after"])
    except ValueError:
        pass
    return None


__all__ = [
    "AuthenticationError",
    "AuthorizationError",
    "MalformedResponseError",
    "RateLimitError",
    "RateLimitInfo",
    "RedditAPIError",
    "RedditClient",
    "TokenProvider",
    "TransportError",
]
