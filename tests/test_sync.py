from __future__ import annotations

from unittest.mock import patch

import pytest
import respx
from httpx import Response

from personal_reddit_search import sync
from personal_reddit_search.config import Settings
from personal_reddit_search.database import Database
from personal_reddit_search.reddit_client import RedditClient, TransportError

from .conftest import make_listing, make_t3


def _client(settings: Settings) -> RedditClient:
    return RedditClient(settings, token_provider=lambda: "fake-access-token")


@respx.mock
def test_transient_failure_triggers_bounded_retry_then_succeeds(
    settings: Settings, db: Database
) -> None:
    page = make_listing([make_t3(id_="r1")], after=None)
    route = respx.get("https://oauth.reddit.com/user/testuser/saved")
    route.side_effect = [
        Response(500, text="server error"),
        Response(500, text="server error"),
        Response(200, json=page),
    ]

    client = _client(settings)
    with patch("personal_reddit_search.sync.time.sleep") as mock_sleep:
        n = sync.sync_saved(client, db, "testuser")

    assert n == 1
    assert mock_sleep.call_count == 2


@respx.mock
def test_transient_failure_exceeds_budget_raises(settings: Settings, db: Database) -> None:
    route = respx.get("https://oauth.reddit.com/user/testuser/saved")
    route.mock(return_value=Response(500, text="server error"))

    client = _client(settings)
    with patch("personal_reddit_search.sync.time.sleep"), pytest.raises(TransportError):
        sync.sync_saved(client, db, "testuser")

    run = db.conn.execute("SELECT status FROM sync_runs ORDER BY id DESC LIMIT 1").fetchone()
    assert run["status"] == "failed"


@respx.mock
def test_rate_limit_sleeps_instead_of_failing(settings: Settings, db: Database) -> None:
    page = make_listing([make_t3(id_="rl1")], after=None)
    route = respx.get("https://oauth.reddit.com/user/testuser/saved")
    route.side_effect = [
        Response(429, headers={"retry-after": "2"}, json={"message": "rate limited"}),
        Response(200, json=page),
    ]

    client = _client(settings)
    with patch("personal_reddit_search.sync.time.sleep") as mock_sleep:
        n = sync.sync_saved(client, db, "testuser")

    assert n == 1
    mock_sleep.assert_called_once_with(2.0)


@respx.mock
def test_sync_resumes_from_checkpoint_after_simulated_crash(
    settings: Settings, db: Database
) -> None:
    page1 = make_listing([make_t3(id_="c1")], after="t3_c1")
    page2 = make_listing([make_t3(id_="c2")], after=None)

    route = respx.get("https://oauth.reddit.com/user/testuser/saved")
    route.side_effect = [
        Response(200, json=page1),
        Response(500, text="boom"),
        Response(500, text="boom"),
        Response(500, text="boom"),
        Response(500, text="boom"),
    ]

    client = _client(settings)
    with patch("personal_reddit_search.sync.time.sleep"), pytest.raises(TransportError):
        sync.sync_saved(client, db, "testuser")

    # Checkpoint should reflect the last successfully committed page.
    assert db.get_checkpoint("saved") == "t3_c1"
    assert db.conn.execute("SELECT COUNT(*) AS n FROM items").fetchone()["n"] == 1

    route.side_effect = [Response(200, json=page2)]
    n = sync.sync_saved(client, db, "testuser")
    assert n == 1
    assert db.conn.execute("SELECT COUNT(*) AS n FROM items").fetchone()["n"] == 2
    assert db.get_checkpoint("saved") is None


@respx.mock
def test_full_resync_clears_checkpoint_and_reconciles_is_saved(
    settings: Settings, db: Database
) -> None:
    old_page = make_listing([make_t3(id_="old1")], after=None)
    route = respx.get("https://oauth.reddit.com/user/testuser/saved")
    route.mock(return_value=Response(200, json=old_page))

    client = _client(settings)
    sync.sync_saved(client, db, "testuser")
    assert (
        db.conn.execute("SELECT is_saved FROM items WHERE reddit_id='old1'").fetchone()["is_saved"]
        == 1
    )

    new_page = make_listing([make_t3(id_="new1")], after=None)
    route.mock(return_value=Response(200, json=new_page))

    sync.full_resync_saved(client, db, "testuser")

    old_row = db.conn.execute("SELECT is_saved FROM items WHERE reddit_id='old1'").fetchone()
    new_row = db.conn.execute("SELECT is_saved FROM items WHERE reddit_id='new1'").fetchone()
    assert old_row["is_saved"] == 0
    assert new_row["is_saved"] == 1
    assert db.get_checkpoint("saved") is None
