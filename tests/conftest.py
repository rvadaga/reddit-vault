from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from personal_reddit_search.config import Settings
from personal_reddit_search.database import Database


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        client_id="test-client-id",
        client_secret="test-client-secret",
        redirect_uri="http://127.0.0.1:65010/callback",
        user_agent="macos:personal-reddit-search:0.1.0 (by /u/testuser)",
        token_path=tmp_path / "token.json",
        database_path=tmp_path / "reddit.db",
    )


@pytest.fixture
def db(settings: Settings) -> Any:
    database = Database(settings.database_path)
    database.apply_migrations()
    yield database
    database.close()


def make_t3(
    *,
    id_: str = "abc123",
    title: str = "a synthetic test post",
    selftext: str = "some synthetic body text",
    subreddit: str = "testsubreddit",
    author: str = "synthetic_user",
    score: int = 42,
    created_utc: float | None = None,
    likes: bool | None = None,
) -> dict[str, Any]:
    return {
        "kind": "t3",
        "data": {
            "id": id_,
            "name": f"t3_{id_}",
            "title": title,
            "selftext": selftext,
            "subreddit": subreddit,
            "subreddit_id": f"t5_{subreddit}",
            "author": author,
            "score": score,
            "created_utc": created_utc if created_utc is not None else 1700000000.0,
            "permalink": f"/r/{subreddit}/comments/{id_}/test_post/",
            "url": f"https://example.com/{id_}",
            "likes": likes,
        },
    }


def make_t1(
    *,
    id_: str = "def456",
    body: str = "some synthetic comment body",
    subreddit: str = "testsubreddit",
    author: str = "synthetic_user",
    score: int = 7,
    created_utc: float | None = None,
    likes: bool | None = None,
) -> dict[str, Any]:
    return {
        "kind": "t1",
        "data": {
            "id": id_,
            "name": f"t1_{id_}",
            "body": body,
            "subreddit": subreddit,
            "subreddit_id": f"t5_{subreddit}",
            "author": author,
            "score": score,
            "created_utc": created_utc if created_utc is not None else 1700000000.0,
            "permalink": f"/r/{subreddit}/comments/xyz/test_post/{id_}/",
            "likes": likes,
        },
    }


def make_t5(
    *,
    id_: str = "t5abc",
    display_name: str = "testsubreddit",
    title: str = "A Test Subreddit",
    subscribers: int = 1234,
) -> dict[str, Any]:
    return {
        "kind": "t5",
        "data": {
            "id": id_,
            "name": f"t5_{id_}",
            "display_name": display_name,
            "title": title,
            "subscribers": subscribers,
            "over18": False,
            "public_description": "a synthetic test subreddit",
            "url": f"/r/{display_name}/",
        },
    }


def make_listing(children: list[dict[str, Any]], after: str | None = None) -> dict[str, Any]:
    return {"kind": "Listing", "data": {"after": after, "before": None, "children": children}}


def near_future(seconds: float = 3600) -> datetime:
    return datetime.now(tz=UTC) + timedelta(seconds=seconds)


def near_past(seconds: float = 10) -> datetime:
    return datetime.now(tz=UTC) - timedelta(seconds=seconds)
