from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from personal_reddit_search.database import Database
from personal_reddit_search.models import ItemType, RedditItem, VoteState


def _item(**overrides: Any) -> RedditItem:
    now = datetime.now(tz=UTC)
    defaults: dict[str, Any] = {
        "reddit_id": "abc123",
        "fullname": "t3_abc123",
        "item_type": ItemType.POST,
        "title": "a synthetic test post",
        "body": "synthetic body text about widgets",
        "subreddit_id": "t5_testsubreddit",
        "subreddit_name": "testsubreddit",
        "author": "synthetic_user",
        "score": 10,
        "created_utc": now,
        "permalink": "https://www.reddit.com/r/testsubreddit/comments/abc123/",
        "url": "https://example.com/abc123",
        "is_saved": True,
        "vote_state": VoteState.UP,
        "is_deleted": False,
        "first_seen_at": now,
        "last_seen_at": now,
        "last_fetched_at": now,
    }
    defaults.update(overrides)
    return RedditItem(**defaults)


def test_migrations_apply_idempotently(db: Database) -> None:
    db.apply_migrations()
    db.apply_migrations()
    row = db.conn.execute("SELECT COUNT(*) AS n FROM schema_migrations").fetchone()
    assert row["n"] == 1


def test_upsert_item_is_idempotent(db: Database) -> None:
    item = _item()
    db.upsert_item(item)
    db.upsert_item(item)

    rows = db.conn.execute("SELECT * FROM items WHERE reddit_id = ?", (item.reddit_id,)).fetchall()
    assert len(rows) == 1
    assert rows[0]["title"] == "a synthetic test post"


def test_upsert_item_updates_fields_but_preserves_first_seen(db: Database) -> None:
    item = _item()
    db.upsert_item(item)
    first_row = db.conn.execute(
        "SELECT first_seen_at FROM items WHERE reddit_id = ?", (item.reddit_id,)
    ).fetchone()

    updated = _item(score=999, title="an updated title")
    db.upsert_item(updated)

    row = db.conn.execute("SELECT * FROM items WHERE reddit_id = ?", (item.reddit_id,)).fetchone()
    assert row["score"] == 999
    assert row["title"] == "an updated title"
    assert row["first_seen_at"] == first_row["first_seen_at"]


def test_fts5_search_finds_inserted_content(db: Database) -> None:
    db.upsert_item(_item(reddit_id="x1", fullname="t3_x1", title="widgets and gadgets", body=None))
    db.upsert_item(_item(reddit_id="x2", fullname="t3_x2", title="unrelated content", body=None))

    rows = db.conn.execute(
        "SELECT reddit_id FROM items_fts WHERE items_fts MATCH 'widgets'"
    ).fetchall()
    assert {r["reddit_id"] for r in rows} == {"x1"}


def test_mark_deleted_clears_fts_but_keeps_row(db: Database) -> None:
    item = _item(reddit_id="d1", fullname="t3_d1", title="secret searchable title")
    db.upsert_item(item)

    db.mark_deleted("d1")

    fts_rows = db.conn.execute(
        "SELECT reddit_id FROM items_fts WHERE items_fts MATCH 'secret'"
    ).fetchall()
    assert fts_rows == []

    row = db.conn.execute("SELECT * FROM items WHERE reddit_id = ?", ("d1",)).fetchone()
    assert row is not None
    assert row["is_deleted"] == 1


def test_checkpoints_round_trip(db: Database) -> None:
    assert db.get_checkpoint("saved") is None
    db.set_checkpoint("saved", "t3_abc")
    assert db.get_checkpoint("saved") == "t3_abc"
    db.set_checkpoint("saved", "t3_def")
    assert db.get_checkpoint("saved") == "t3_def"
    db.clear_checkpoint("saved")
    assert db.get_checkpoint("saved") is None
