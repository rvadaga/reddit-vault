"""SQLite + FTS5 persistence layer.

FTS5 design: `items_fts` is a standalone table (no `content=` linkage/triggers)
kept in sync manually here on upsert/mark_deleted. This is simpler than a
content-linked table and is sufficient at personal-account scale. See
docs/architecture.md.
"""

from __future__ import annotations

import logging
import os
import sqlite3
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .models import RedditItem, Subreddit

logger = logging.getLogger(__name__)

_MIGRATIONS_DIR = Path(__file__).resolve().parent.parent.parent / "migrations"


def _now_iso() -> str:
    return datetime.now(tz=UTC).isoformat()


class Database:
    def __init__(self, database_path: os.PathLike[str] | str) -> None:
        self.path = Path(database_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path))
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA foreign_keys=ON")

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> Database:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # -- migrations -----------------------------------------------------------

    def apply_migrations(self, migrations_dir: Path | None = None) -> None:
        migrations_dir = migrations_dir or _MIGRATIONS_DIR
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations "
            "(version TEXT PRIMARY KEY, applied_at TEXT NOT NULL)"
        )
        applied = {
            row["version"] for row in self.conn.execute("SELECT version FROM schema_migrations")
        }

        for path in sorted(migrations_dir.glob("*.sql")):
            version = path.stem
            if version in applied:
                continue
            sql = path.read_text(encoding="utf-8")
            self.conn.executescript(sql)
            self.conn.execute(
                "INSERT OR IGNORE INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                (version, _now_iso()),
            )
            self.conn.commit()
            logger.info("Applied migration %s", version)

    # -- items ------------------------------------------------------------------

    def upsert_item(self, item: RedditItem) -> None:
        row = self.conn.execute(
            "SELECT first_seen_at FROM items WHERE reddit_id = ?", (item.reddit_id,)
        ).fetchone()
        first_seen_at = row["first_seen_at"] if row else item.first_seen_at.isoformat()
        now = _now_iso()

        self.conn.execute(
            """
            INSERT INTO items (
                reddit_id, fullname, item_type, title, body, subreddit_id,
                subreddit_name, author, score, created_utc, permalink, url,
                is_saved, vote_state, is_deleted, first_seen_at, last_seen_at,
                last_fetched_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(reddit_id) DO UPDATE SET
                fullname=excluded.fullname,
                item_type=excluded.item_type,
                title=excluded.title,
                body=excluded.body,
                subreddit_id=excluded.subreddit_id,
                subreddit_name=excluded.subreddit_name,
                author=excluded.author,
                score=excluded.score,
                created_utc=excluded.created_utc,
                permalink=excluded.permalink,
                url=excluded.url,
                is_saved=excluded.is_saved,
                vote_state=excluded.vote_state,
                is_deleted=excluded.is_deleted,
                last_seen_at=excluded.last_seen_at,
                last_fetched_at=excluded.last_fetched_at
            """,
            (
                item.reddit_id,
                item.fullname,
                item.item_type.value,
                item.title,
                item.body,
                item.subreddit_id,
                item.subreddit_name,
                item.author,
                item.score,
                item.created_utc.isoformat(),
                item.permalink,
                item.url,
                int(item.is_saved),
                item.vote_state.value,
                int(item.is_deleted),
                first_seen_at,
                now,
                now,
            ),
        )

        self.conn.execute("DELETE FROM items_fts WHERE reddit_id = ?", (item.reddit_id,))
        if not item.is_deleted:
            self.conn.execute(
                "INSERT INTO items_fts (reddit_id, title, body, subreddit_name, author) "
                "VALUES (?, ?, ?, ?, ?)",
                (item.reddit_id, item.title, item.body, item.subreddit_name, item.author),
            )
        self.conn.commit()

    def upsert_subreddit(self, sub: Subreddit) -> None:
        row = self.conn.execute(
            "SELECT first_seen_at FROM subreddits WHERE subreddit_id = ?", (sub.subreddit_id,)
        ).fetchone()
        first_seen_at = row["first_seen_at"] if row else sub.first_seen_at.isoformat()
        now = _now_iso()

        self.conn.execute(
            """
            INSERT INTO subreddits (
                subreddit_id, name, title, subscribers, over_18,
                public_description, url, first_seen_at, last_seen_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(subreddit_id) DO UPDATE SET
                name=excluded.name,
                title=excluded.title,
                subscribers=excluded.subscribers,
                over_18=excluded.over_18,
                public_description=excluded.public_description,
                url=excluded.url,
                last_seen_at=excluded.last_seen_at
            """,
            (
                sub.subreddit_id,
                sub.name,
                sub.title,
                sub.subscribers,
                int(sub.over_18),
                sub.public_description,
                sub.url,
                first_seen_at,
                now,
            ),
        )
        self.conn.commit()

    def mark_deleted(self, reddit_id: str) -> None:
        self.conn.execute("UPDATE items SET is_deleted = 1 WHERE reddit_id = ?", (reddit_id,))
        self.conn.execute("DELETE FROM items_fts WHERE reddit_id = ?", (reddit_id,))
        self.conn.commit()

    def unset_saved_except(self, reddit_ids: Iterable[str]) -> int:
        """Clear is_saved for any currently-saved item not in `reddit_ids`.

        Used by full_resync reconciliation for the `saved` source: after a
        complete re-listing, anything still marked saved but not observed in
        this run is no longer saved.
        """
        ids = list(reddit_ids)
        if not ids:
            cur = self.conn.execute("UPDATE items SET is_saved = 0 WHERE is_saved = 1")
        else:
            placeholders = ",".join("?" for _ in ids)
            cur = self.conn.execute(
                f"UPDATE items SET is_saved = 0 WHERE is_saved = 1 "
                f"AND reddit_id NOT IN ({placeholders})",
                ids,
            )
        self.conn.commit()
        return cur.rowcount

    # -- sync bookkeeping ---------------------------------------------------------

    def record_sync_run(
        self,
        source: str,
        started_at: datetime,
        finished_at: datetime | None,
        status: str,
        items_upserted: int,
        error: str | None = None,
    ) -> None:
        self.conn.execute(
            "INSERT INTO sync_runs (source, started_at, finished_at, status, "
            "items_upserted, error) VALUES (?, ?, ?, ?, ?, ?)",
            (
                source,
                started_at.isoformat(),
                finished_at.isoformat() if finished_at else None,
                status,
                items_upserted,
                error,
            ),
        )
        self.conn.commit()

    def get_last_sync_time(self, source: str) -> str | None:
        row = self.conn.execute(
            "SELECT finished_at FROM sync_runs WHERE source = ? AND status = 'success' "
            "ORDER BY id DESC LIMIT 1",
            (source,),
        ).fetchone()
        return row["finished_at"] if row else None

    def get_checkpoint(self, source: str) -> str | None:
        row = self.conn.execute(
            "SELECT after_cursor FROM checkpoints WHERE source = ?", (source,)
        ).fetchone()
        return row["after_cursor"] if row else None

    def set_checkpoint(self, source: str, after_cursor: str | None) -> None:
        self.conn.execute(
            "INSERT INTO checkpoints (source, after_cursor, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(source) DO UPDATE SET after_cursor=excluded.after_cursor, "
            "updated_at=excluded.updated_at",
            (source, after_cursor, _now_iso()),
        )
        self.conn.commit()

    def clear_checkpoint(self, source: str) -> None:
        self.conn.execute("DELETE FROM checkpoints WHERE source = ?", (source,))
        self.conn.commit()

    # -- stats ----------------------------------------------------------------------

    def stats(self) -> dict[str, Any]:
        by_type = {
            row["item_type"]: row["n"]
            for row in self.conn.execute(
                "SELECT item_type, COUNT(*) AS n FROM items GROUP BY item_type"
            )
        }
        saved_count = self.conn.execute(
            "SELECT COUNT(*) AS n FROM items WHERE is_saved = 1"
        ).fetchone()["n"]
        upvoted_count = self.conn.execute(
            "SELECT COUNT(*) AS n FROM items WHERE vote_state = 'up'"
        ).fetchone()["n"]
        subreddit_count = self.conn.execute("SELECT COUNT(*) AS n FROM subreddits").fetchone()["n"]
        deleted_count = self.conn.execute(
            "SELECT COUNT(*) AS n FROM items WHERE is_deleted = 1"
        ).fetchone()["n"]

        last_sync = {
            row["source"]: self.get_last_sync_time(row["source"])
            for row in self.conn.execute("SELECT DISTINCT source FROM sync_runs")
        }

        db_size_bytes = self.path.stat().st_size if self.path.exists() else 0

        return {
            "items_by_type": by_type,
            "saved_count": saved_count,
            "upvoted_count": upvoted_count,
            "subreddit_count": subreddit_count,
            "deleted_count": deleted_count,
            "last_sync": last_sync,
            "db_size_bytes": db_size_bytes,
        }


__all__ = ["Database"]
