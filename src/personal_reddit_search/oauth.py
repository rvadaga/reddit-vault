"""Reddit OAuth2 authorization-code flow (script app, no write scopes).

Ref: https://github.com/reddit-archive/reddit/wiki/OAuth2 (archived community
wiki — best-effort, not official current docs; verify against
https://developers.reddit.com if behavior seems off). See
docs/reddit-api-usage.md for open questions/assumptions.
"""

from __future__ import annotations

import json
import logging
import os
import secrets
import stat
import threading
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse

import httpx
from pydantic import BaseModel, SecretStr

from .config import Settings

logger = logging.getLogger(__name__)

AUTHORIZE_URL = "https://www.reddit.com/api/v1/authorize"
TOKEN_URL = "https://www.reddit.com/api/v1/access_token"

# Refresh proactively when the access token has this little time left.
_REFRESH_MARGIN = timedelta(seconds=60)


class OAuthStateMismatchError(RuntimeError):
    """Raised when the `state` returned by Reddit doesn't match what we sent."""


class NotAuthenticatedError(RuntimeError):
    """Raised when no token is stored and the caller needs to run `auth login`."""

    def __init__(self) -> None:
        super().__init__("No stored credentials. Run `reddit-search auth login` first.")


class TokenExchangeError(RuntimeError):
    """Raised when Reddit's token endpoint returns an error."""


class TokenSet(BaseModel):
    access_token: SecretStr
    refresh_token: SecretStr | None = None
    expires_at: datetime
    scope: str
    token_type: str = "bearer"


def _mask(token: SecretStr | str) -> str:
    value = token.get_secret_value() if isinstance(token, SecretStr) else token
    if not value:
        return "<empty>"
    return f"{value[:6]}...redacted..."


def generate_state() -> str:
    return secrets.token_urlsafe(32)


def build_authorize_url(settings: Settings, state: str, scopes: list[str]) -> str:
    params = {
        "client_id": settings.client_id,
        "response_type": "code",
        "state": state,
        "redirect_uri": settings.redirect_uri,
        "duration": "permanent",
        "scope": " ".join(scopes),
    }
    return f"{AUTHORIZE_URL}?{urlencode(params)}"


class _CallbackResult:
    def __init__(self) -> None:
        self.code: str | None = None
        self.state: str | None = None
        self.error: str | None = None


def _make_callback_handler(result: _CallbackResult, path: str) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 (stdlib method name)
            parsed = urlparse(self.path)
            if parsed.path != path:
                self.send_response(404)
                self.end_headers()
                return
            qs = parse_qs(parsed.query)
            result.code = qs.get("code", [None])[0]
            result.state = qs.get("state", [None])[0]
            result.error = qs.get("error", [None])[0]

            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            body = (
                "Authentication complete. You can close this tab and return to the terminal."
                if not result.error
                else f"Authentication failed: {result.error}"
            )
            self.wfile.write(body.encode("utf-8"))

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            logger.debug("callback server: " + format, *args)

    return Handler


def receive_authorization_callback(
    settings: Settings, expected_state: str, *, timeout: float = 300.0
) -> str:
    """Run a local HTTP server bound to 127.0.0.1 to capture the OAuth redirect.

    Returns the authorization `code`. Raises OAuthStateMismatchError if the
    `state` param doesn't match what we sent.
    """
    parsed = urlparse(settings.redirect_uri)
    host = parsed.hostname or "127.0.0.1"
    if host not in ("127.0.0.1", "localhost"):
        raise ValueError("REDDIT_REDIRECT_URI must point at 127.0.0.1 for the local callback")
    port = parsed.port or 65010
    path = parsed.path or "/callback"

    result = _CallbackResult()
    handler_cls = _make_callback_handler(result, path)
    server = HTTPServer(("127.0.0.1", port), handler_cls)
    server.timeout = timeout

    thread = threading.Thread(target=server.handle_request, daemon=True)
    thread.start()
    thread.join(timeout=timeout + 5)
    server.server_close()

    if result.error:
        raise TokenExchangeError(f"Reddit returned an authorization error: {result.error}")
    if not result.code or not result.state:
        raise TokenExchangeError("Timed out waiting for the OAuth redirect callback.")
    if result.state != expected_state:
        raise OAuthStateMismatchError("OAuth state mismatch — possible CSRF, aborting.")
    return result.code


def exchange_code_for_tokens(settings: Settings, code: str, redirect_uri: str) -> TokenSet:
    data = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
    }
    resp = httpx.post(
        TOKEN_URL,
        data=data,
        auth=(settings.client_id, settings.client_secret.get_secret_value()),
        headers={"User-Agent": settings.user_agent},
        timeout=30.0,
    )
    return _tokenset_from_response(resp)


def refresh_access_token(settings: Settings, refresh_token: str) -> TokenSet:
    data = {"grant_type": "refresh_token", "refresh_token": refresh_token}
    resp = httpx.post(
        TOKEN_URL,
        data=data,
        auth=(settings.client_id, settings.client_secret.get_secret_value()),
        headers={"User-Agent": settings.user_agent},
        timeout=30.0,
    )
    tokenset = _tokenset_from_response(resp)
    if tokenset.refresh_token is None:
        # Reddit doesn't always return a new refresh_token on refresh; keep the old one.
        tokenset = tokenset.model_copy(update={"refresh_token": SecretStr(refresh_token)})
    return tokenset


def _tokenset_from_response(resp: httpx.Response) -> TokenSet:
    if resp.status_code != 200:
        raise TokenExchangeError(
            f"Reddit token endpoint returned HTTP {resp.status_code}: {resp.text[:200]}"
        )
    try:
        payload = resp.json()
    except ValueError as exc:
        raise TokenExchangeError("Reddit token endpoint returned non-JSON response") from exc

    if "error" in payload:
        raise TokenExchangeError(f"Reddit token endpoint error: {payload['error']}")

    access_token = payload.get("access_token")
    if not access_token:
        raise TokenExchangeError("Reddit token endpoint response missing access_token")

    expires_in = payload.get("expires_in", 3600)
    expires_at = datetime.now(tz=UTC) + timedelta(seconds=float(expires_in))
    refresh_token = payload.get("refresh_token")

    return TokenSet(
        access_token=SecretStr(access_token),
        refresh_token=SecretStr(refresh_token) if refresh_token else None,
        expires_at=expires_at,
        scope=payload.get("scope", ""),
        token_type=payload.get("token_type", "bearer"),
    )


class TokenStore:
    """Persists a TokenSet as JSON at settings.token_path with 0600 permissions."""

    def __init__(self, path: os.PathLike[str]) -> None:
        self.path = os.fspath(path)

    def load(self) -> TokenSet | None:
        try:
            with open(self.path, encoding="utf-8") as f:
                raw = json.load(f)
        except FileNotFoundError:
            return None
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("Failed to load token file at %s: %s", self.path, exc)
            return None

        try:
            return TokenSet.model_validate(raw)
        except Exception as exc:  # pydantic ValidationError, kept broad intentionally
            logger.warning("Token file at %s is corrupt/invalid: %s", self.path, exc)
            return None

    def save(self, tokenset: TokenSet) -> None:
        parent = os.path.dirname(self.path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        payload = tokenset.model_dump(mode="json")
        payload["access_token"] = tokenset.access_token.get_secret_value()
        payload["refresh_token"] = (
            tokenset.refresh_token.get_secret_value() if tokenset.refresh_token else None
        )
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(payload, f)
        os.chmod(self.path, stat.S_IRUSR | stat.S_IWUSR)


def ensure_valid_token(settings: Settings, store: TokenStore) -> TokenSet:
    """Load the stored token, refreshing it if it's near/at expiry."""
    tokenset = store.load()
    if tokenset is None:
        raise NotAuthenticatedError()

    if datetime.now(tz=UTC) >= tokenset.expires_at - _REFRESH_MARGIN:
        if tokenset.refresh_token is None:
            raise NotAuthenticatedError()
        logger.info("Access token near expiry, refreshing (%s)", _mask(tokenset.access_token))
        refreshed = refresh_access_token(settings, tokenset.refresh_token.get_secret_value())
        store.save(refreshed)
        return refreshed

    return tokenset


__all__ = [
    "AUTHORIZE_URL",
    "TOKEN_URL",
    "NotAuthenticatedError",
    "OAuthStateMismatchError",
    "TokenExchangeError",
    "TokenSet",
    "TokenStore",
    "build_authorize_url",
    "ensure_valid_token",
    "exchange_code_for_tokens",
    "generate_state",
    "receive_authorization_callback",
    "refresh_access_token",
]
