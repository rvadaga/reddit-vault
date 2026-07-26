from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from personal_reddit_search.database import Database
from personal_reddit_search.models import ItemType, RedditItem, VoteState
from personal_reddit_search.search import FTS5SearchBackend


def _item(**overrides: Any) -> RedditItem:
    now = datetime.now(tz=UTC)
    defaults: dict[str, Any] = {
        "reddit_id": "abc123",
        "fullname": "t3_abc123",
        "item_type": ItemType.POST,
        "title": "a synthetic test post about widgets",
        "body": "synthetic body text",
        "subreddit_id": "t5_testsubreddit",
        "subreddit_name": "testsubreddit",
        "author": "synthetic_user",
        "score": 10,
        "created_utc": now,
        "permalink": "https://www.reddit.com/r/testsubreddit/comments/abc123/",
        "url": "https://example.com/abc123",
        "is_saved": True,
        "vote_state": VoteState.NONE,
        "is_deleted": False,
        "first_seen_at": now,
        "last_seen_at": now,
        "last_fetched_at": now,
    }
    defaults.update(overrides)
    return RedditItem(**defaults)


def test_keyword_search(db: Database) -> None:
    db.upsert_item(_item(reddit_id="k1", fullname="t3_k1", title="a post about gizmos"))
    db.upsert_item(_item(reddit_id="k2", fullname="t3_k2", title="unrelated post"))

    backend = FTS5SearchBackend(db)
    results = backend.search("gizmos")
    assert [r.reddit_id for r in results] == ["k1"]


def test_phrase_search(db: Database) -> None:
    db.upsert_item(_item(reddit_id="p1", fullname="t3_p1", title="the quick brown fox jumps"))
    db.upsert_item(_item(reddit_id="p2", fullname="t3_p2", title="quick jumps brown fox"))

    backend = FTS5SearchBackend(db)
    results = backend.search('"quick brown fox"')
    assert [r.reddit_id for r in results] == ["p1"]


def test_filter_by_source_type_and_subreddit(db: Database) -> None:
    db.upsert_item(
        _item(
            reddit_id="f1",
            fullname="t3_f1",
            title="filtertest saved post",
            is_saved=True,
            vote_state=VoteState.NONE,
            item_type=ItemType.POST,
            subreddit_name="alpha",
        )
    )
    db.upsert_item(
        _item(
            reddit_id="f2",
            fullname="t1_f2",
            title=None,
            body="filtertest upvoted comment",
            is_saved=False,
            vote_state=VoteState.UP,
            item_type=ItemType.COMMENT,
            subreddit_name="beta",
        )
    )

    backend = FTS5SearchBackend(db)

    saved_only = backend.search("filtertest", sources=["saved"])
    assert [r.reddit_id for r in saved_only] == ["f1"]

    upvoted_only = backend.search("filtertest", sources=["upvoted"])
    assert [r.reddit_id for r in upvoted_only] == ["f2"]

    comments_only = backend.search("filtertest", item_types=[ItemType.COMMENT])
    assert [r.reddit_id for r in comments_only] == ["f2"]

    alpha_only = backend.search("filtertest", subreddit="alpha")
    assert [r.reddit_id for r in alpha_only] == ["f1"]


def test_malformed_missing_fields_dont_crash_indexing(db: Database) -> None:
    item = _item(reddit_id="m1", fullname="t3_m1", title=None, body=None)
    db.upsert_item(item)  # should not raise

    backend = FTS5SearchBackend(db)
    results = backend.search("synthetic_user")  # author is still indexed
    assert any(r.reddit_id == "m1" for r in results)


def test_duplicate_items_across_saved_and_upvoted_dedupe_to_one_row(db: Database) -> None:
    shared_id = "dup1"
    saved_version = _item(
        reddit_id=shared_id,
        fullname="t3_dup1",
        title="dedupe test item",
        is_saved=True,
        vote_state=VoteState.NONE,
    )
    db.upsert_item(saved_version)

    upvoted_version = _item(
        reddit_id=shared_id,
        fullname="t3_dup1",
        title="dedupe test item",
        is_saved=False,
        vote_state=VoteState.UP,
    )
    db.upsert_item(upvoted_version)

    rows = db.conn.execute("SELECT * FROM items WHERE reddit_id = ?", (shared_id,)).fetchall()
    assert len(rows) == 1
    # Last upsert wins for is_saved/vote_state (matches ON CONFLICT DO UPDATE semantics).
    assert rows[0]["is_saved"] == 0
    assert rows[0]["vote_state"] == "up"
