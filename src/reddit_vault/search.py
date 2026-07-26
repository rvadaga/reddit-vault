"""Local full-text search over the synced SQLite+FTS5 store.

`SearchBackend` is a Protocol so a future embeddings-based backend could
implement the same interface without changing cli.py or sync.py — see
docs/architecture.md.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal, Protocol

from .database import Database
from .models import ItemType, RedditItem, VoteState

Sort = Literal["relevance", "created"]


class SearchBackend(Protocol):
    def search(
        self,
        query: str,
        *,
        item_types: list[ItemType] | None = None,
        sources: list[str] | None = None,
        subreddit: str | None = None,
        sort: Sort = "relevance",
        limit: int = 25,
    ) -> list[RedditItem]: ...


def _row_to_item(row: Any) -> RedditItem:
    return RedditItem(
        reddit_id=row["reddit_id"],
        fullname=row["fullname"],
        item_type=ItemType(row["item_type"]),
        title=row["title"],
        body=row["body"],
        subreddit_id=row["subreddit_id"],
        subreddit_name=row["subreddit_name"],
        author=row["author"],
        score=row["score"],
        created_utc=datetime.fromisoformat(row["created_utc"])
        if row["created_utc"]
        else datetime.now(tz=UTC),
        permalink=row["permalink"],
        url=row["url"],
        is_saved=bool(row["is_saved"]),
        vote_state=VoteState(row["vote_state"]),
        is_deleted=bool(row["is_deleted"]),
        first_seen_at=datetime.fromisoformat(row["first_seen_at"]),
        last_seen_at=datetime.fromisoformat(row["last_seen_at"]),
        last_fetched_at=datetime.fromisoformat(row["last_fetched_at"]),
    )


class FTS5SearchBackend:
    """Search backend on top of the items/items_fts tables.

    Query quirks: the user's query is passed to FTS5 MATCH with minimal
    transformation, so FTS5 query syntax works as-is — e.g. `"exact phrase"`
    for phrase search, `foo OR bar`, `foo NOT bar`, `foo*` prefix search. A
    bare multi-word query like `foo bar` is treated by FTS5 as an implicit
    AND of the two terms.
    """

    def __init__(self, db: Database) -> None:
        self._db = db

    def search(
        self,
        query: str,
        *,
        item_types: list[ItemType] | None = None,
        sources: list[str] | None = None,
        subreddit: str | None = None,
        sort: Sort = "relevance",
        limit: int = 25,
    ) -> list[RedditItem]:
        conditions = ["items.is_deleted = 0"]
        params: list[Any] = [query]

        if item_types:
            placeholders = ",".join("?" for _ in item_types)
            conditions.append(f"items.item_type IN ({placeholders})")
            params.extend(t.value for t in item_types)

        if sources:
            source_conditions = []
            for source in sources:
                if source == "saved":
                    source_conditions.append("items.is_saved = 1")
                elif source == "upvoted":
                    source_conditions.append("items.vote_state = 'up'")
            if source_conditions:
                conditions.append("(" + " OR ".join(source_conditions) + ")")

        if subreddit:
            conditions.append("items.subreddit_name = ?")
            params.append(subreddit)

        where_clause = " AND ".join(conditions)
        order_clause = "bm25(items_fts)" if sort == "relevance" else "items.created_utc DESC"

        sql = f"""
            SELECT items.*
            FROM items_fts
            JOIN items ON items.reddit_id = items_fts.reddit_id
            WHERE items_fts MATCH ? AND {where_clause}
            ORDER BY {order_clause}
            LIMIT ?
        """
        params.append(limit)

        rows = self._db.conn.execute(sql, params).fetchall()
        return [_row_to_item(row) for row in rows]


__all__ = ["FTS5SearchBackend", "SearchBackend"]
