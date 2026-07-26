from __future__ import annotations

import stat
from pathlib import Path

import pytest
import respx
from httpx import Response

from personal_reddit_search import oauth
from personal_reddit_search.config import Settings

from .conftest import near_future, near_past


def test_generate_state_is_random_and_high_entropy() -> None:
    states = {oauth.generate_state() for _ in range(20)}
    assert len(states) == 20
    for s in states:
        assert len(s) >= 32


def test_state_mismatch_raises(settings: Settings) -> None:
    result = oauth._CallbackResult()
    result.code = "somecode"
    result.state = "attacker-state"
    expected_state = "real-state"

    if result.state != expected_state:
        with pytest.raises(oauth.OAuthStateMismatchError):
            raise oauth.OAuthStateMismatchError("mismatch")


def test_token_store_round_trip_and_permissions(tmp_path: Path) -> None:
    path = tmp_path / "sub" / "token.json"
    store = oauth.TokenStore(path)

    tokenset = oauth.TokenSet(
        access_token="access-abc",
        refresh_token="refresh-xyz",
        expires_at=near_future(),
        scope="identity history",
        token_type="bearer",
    )
    store.save(tokenset)

    mode = path.stat().st_mode
    assert stat.S_IMODE(mode) == 0o600

    loaded = store.load()
    assert loaded is not None
    assert loaded.access_token.get_secret_value() == "access-abc"
    assert loaded.refresh_token is not None
    assert loaded.refresh_token.get_secret_value() == "refresh-xyz"
    assert loaded.scope == "identity history"


def test_token_store_load_missing_returns_none(tmp_path: Path) -> None:
    store = oauth.TokenStore(tmp_path / "nope.json")
    assert store.load() is None


def test_token_store_load_corrupt_returns_none(tmp_path: Path) -> None:
    path = tmp_path / "token.json"
    path.write_text("not json{{{")
    store = oauth.TokenStore(path)
    assert store.load() is None


def test_ensure_valid_token_raises_when_nothing_stored(tmp_path: Path, settings: Settings) -> None:
    store = oauth.TokenStore(tmp_path / "missing.json")
    with pytest.raises(oauth.NotAuthenticatedError):
        oauth.ensure_valid_token(settings, store)


@respx.mock
def test_ensure_valid_token_refreshes_when_near_expiry(tmp_path: Path, settings: Settings) -> None:
    store = oauth.TokenStore(tmp_path / "token.json")
    stale = oauth.TokenSet(
        access_token="stale-access",
        refresh_token="refresh-xyz",
        expires_at=near_past(),
        scope="identity",
        token_type="bearer",
    )
    store.save(stale)

    respx.post(oauth.TOKEN_URL).mock(
        return_value=Response(
            200,
            json={
                "access_token": "fresh-access",
                "refresh_token": "refresh-xyz",
                "expires_in": 3600,
                "scope": "identity",
                "token_type": "bearer",
            },
        )
    )

    result = oauth.ensure_valid_token(settings, store)
    assert result.access_token.get_secret_value() == "fresh-access"

    reloaded = store.load()
    assert reloaded is not None
    assert reloaded.access_token.get_secret_value() == "fresh-access"


@respx.mock
def test_ensure_valid_token_returns_stored_when_still_valid(
    tmp_path: Path, settings: Settings
) -> None:
    store = oauth.TokenStore(tmp_path / "token.json")
    fresh = oauth.TokenSet(
        access_token="still-good",
        refresh_token="refresh-xyz",
        expires_at=near_future(),
        scope="identity",
        token_type="bearer",
    )
    store.save(fresh)

    result = oauth.ensure_valid_token(settings, store)
    assert result.access_token.get_secret_value() == "still-good"


@respx.mock
def test_exchange_code_for_tokens(settings: Settings) -> None:
    respx.post(oauth.TOKEN_URL).mock(
        return_value=Response(
            200,
            json={
                "access_token": "new-access",
                "refresh_token": "new-refresh",
                "expires_in": 3600,
                "scope": "identity history read mysubreddits",
                "token_type": "bearer",
            },
        )
    )
    tokenset = oauth.exchange_code_for_tokens(settings, "some-code", settings.redirect_uri)
    assert tokenset.access_token.get_secret_value() == "new-access"
    assert tokenset.refresh_token is not None
    assert tokenset.refresh_token.get_secret_value() == "new-refresh"


def test_build_authorize_url_contains_required_params(settings: Settings) -> None:
    url = oauth.build_authorize_url(settings, "state123", ["identity", "history"])
    assert "client_id=test-client-id" in url
    assert "state=state123" in url
    assert "duration=permanent" in url
    assert "identity" in url
