"""Sync orchestration: pages through Reddit listings and upserts into the DB.

Retry/backoff strategy: transient failures (TransportError, 5xx) get bounded
retries with exponential backoff + jitter; RateLimitError sleeps for
`retry_after` (or a default) instead of consuming the retry budget — we slow
down rather than fail on rate limits. On an unrecoverable error mid-run, the
checkpoint is left at the last successfully-committed page so a re-run
resumes rather than restarting or corrupting state, and the sync_runs row is
recorded as failed.
"""

from __future__ import annotations

import logging
import random
import time
from datetime import UTC, datetime
from enum import StrEnum

from .database import Database
from .models import ListingPage, RedditItem, Subreddit
from .reddit_client import RateLimitError, RedditClient, TransportError

logger = logging.getLogger(__name__)

MAX_RETRIES = 3
BASE_BACKOFF_SECONDS = 1.0
DEFAULT_RATE_LIMIT_SLEEP_SECONDS = 5.0
PAGE_LIMIT = 100


class SyncSource(StrEnum):
    SAVED = "saved"
    UPVOTED = "upvoted"
    SUBREDDITS = "subreddits"


def _sleep(seconds: float) -> None:
    time.sleep(seconds)


def _with_retries(fn: object, *args: object, **kwargs: object) -> object:
    """Call `fn`, retrying on TransportError with backoff+jitter and sleeping
    (without consuming the retry budget) on RateLimitError."""
    assert callable(fn)
    attempt = 0
    while True:
        try:
            return fn(*args, **kwargs)
        except RateLimitError as exc:
            wait = (
                exc.retry_after if exc.retry_after is not None else DEFAULT_RATE_LIMIT_SLEEP_SECONDS
            )
            logger.warning("Rate limited, sleeping %.1fs before retrying", wait)
            _sleep(wait)
            continue
        except TransportError:
            attempt += 1
            if attempt > MAX_RETRIES:
                raise
            backoff = BASE_BACKOFF_SECONDS * (2 ** (attempt - 1)) + random.uniform(0, 0.5)
            logger.warning(
                "Transient error (attempt %d/%d), backing off %.1fs", attempt, MAX_RETRIES, backoff
            )
            _sleep(backoff)


def _run_paged_sync(
    db: Database,
    source: SyncSource,
    page_fn: object,
    upsert_fn: object,
) -> int:
    """Shared paging loop: reads checkpoint, pages via `after`, upserts each
    item/subreddit, advances the checkpoint after each committed page."""
    started_at = datetime.now(tz=UTC)
    after = db.get_checkpoint(source.value)
    items_upserted = 0

    try:
        while True:
            page = _with_retries(page_fn, after=after)
            for record in page.items:  # type: ignore[attr-defined]
                upsert_fn(record)  # type: ignore[operator]
                items_upserted += 1

            after = page.after  # type: ignore[attr-defined]
            db.set_checkpoint(source.value, after)

            if not after:
                break
    except Exception as exc:
        db.record_sync_run(
            source.value, started_at, datetime.now(tz=UTC), "failed", items_upserted, str(exc)
        )
        raise

    db.record_sync_run(source.value, started_at, datetime.now(tz=UTC), "success", items_upserted)
    return items_upserted


def sync_saved(client: RedditClient, db: Database, username: str) -> int:
    def page_fn(after: str | None) -> object:
        return client.get_saved(username, after=after, limit=PAGE_LIMIT)

    def upsert_fn(item: RedditItem) -> None:
        db.upsert_item(item)

    return _run_paged_sync(db, SyncSource.SAVED, page_fn, upsert_fn)


def sync_upvoted(client: RedditClient, db: Database, username: str) -> int:
    def page_fn(after: str | None) -> object:
        return client.get_upvoted(username, after=after, limit=PAGE_LIMIT)

    def upsert_fn(item: RedditItem) -> None:
        db.upsert_item(item)

    return _run_paged_sync(db, SyncSource.UPVOTED, page_fn, upsert_fn)


def sync_subreddits(client: RedditClient, db: Database) -> int:
    def page_fn(after: str | None) -> object:
        return client.get_subscribed_subreddits(after=after, limit=PAGE_LIMIT)

    def upsert_fn(sub: Subreddit) -> None:
        db.upsert_subreddit(sub)

    return _run_paged_sync(db, SyncSource.SUBREDDITS, page_fn, upsert_fn)


def sync_all(client: RedditClient, db: Database, username: str) -> dict[str, int]:
    return {
        SyncSource.SAVED.value: sync_saved(client, db, username),
        SyncSource.UPVOTED.value: sync_upvoted(client, db, username),
        SyncSource.SUBREDDITS.value: sync_subreddits(client, db),
    }


def full_resync(source: SyncSource, db: Database) -> None:
    """Clear the checkpoint for `source` so the next sync starts from the
    beginning. Does not delete existing items — upserts naturally reconcile
    most fields. Reconciliation of `is_saved` (for the SAVED source) is the
    caller's responsibility after the paged sync completes, via
    Database.unset_saved_except — see full_resync_saved below."""
    db.clear_checkpoint(source.value)


def full_resync_saved(client: RedditClient, db: Database, username: str) -> int:
    full_resync(SyncSource.SAVED, db)
    started_at = datetime.now(tz=UTC)
    after: str | None = None
    seen_ids: list[str] = []
    items_upserted = 0

    try:
        while True:
            page = _with_retries(client.get_saved, username, after=after, limit=PAGE_LIMIT)
            assert isinstance(page, ListingPage)
            for item in page.items:
                db.upsert_item(item)
                seen_ids.append(item.reddit_id)
                items_upserted += 1

            after = page.after
            db.set_checkpoint(SyncSource.SAVED.value, after)
            if not after:
                break

        db.unset_saved_except(seen_ids)
    except Exception as exc:
        db.record_sync_run(
            SyncSource.SAVED.value,
            started_at,
            datetime.now(tz=UTC),
            "failed",
            items_upserted,
            str(exc),
        )
        raise

    db.record_sync_run(
        SyncSource.SAVED.value, started_at, datetime.now(tz=UTC), "success", items_upserted
    )
    return items_upserted


def full_resync_upvoted(client: RedditClient, db: Database, username: str) -> int:
    full_resync(SyncSource.UPVOTED, db)
    return sync_upvoted(client, db, username)


def full_resync_subreddits(client: RedditClient, db: Database) -> int:
    full_resync(SyncSource.SUBREDDITS, db)
    return sync_subreddits(client, db)


__all__ = [
    "SyncSource",
    "full_resync",
    "full_resync_saved",
    "full_resync_subreddits",
    "full_resync_upvoted",
    "sync_all",
    "sync_saved",
    "sync_subreddits",
    "sync_upvoted",
]
