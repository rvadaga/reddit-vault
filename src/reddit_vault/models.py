"""Domain models and tolerant parsers for Reddit API "Listing" children.

Reddit's Listing envelope wraps children of kind t1 (comment), t3 (link/post),
or t5 (subreddit). Real-world responses are frequently missing or null fields
(deleted authors, removed bodies, suspended accounts, etc.), so parsing here
is deliberately defensive: every optional field is read with ``.get()`` and a
missing "truly required" field (id/name) raises ``MalformedRecordError``
rather than being silently dropped.
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel


class MalformedRecordError(ValueError):
    """Raised when a Reddit API record is missing a field required to parse it."""


class ItemType(StrEnum):
    POST = "post"
    COMMENT = "comment"


class VoteState(StrEnum):
    UP = "up"
    DOWN = "down"
    NONE = "none"
    UNKNOWN = "unknown"


class RedditItem(BaseModel):
    reddit_id: str
    fullname: str
    item_type: ItemType
    title: str | None = None
    body: str | None = None
    subreddit_id: str | None = None
    subreddit_name: str
    author: str | None = None
    score: int | None = None
    created_utc: datetime
    permalink: str | None = None
    url: str | None = None
    is_saved: bool = False
    vote_state: VoteState = VoteState.UNKNOWN
    is_deleted: bool = False
    first_seen_at: datetime
    last_seen_at: datetime
    last_fetched_at: datetime


class Subreddit(BaseModel):
    subreddit_id: str
    name: str
    title: str | None = None
    subscribers: int | None = None
    over_18: bool = False
    public_description: str | None = None
    url: str | None = None
    first_seen_at: datetime
    last_seen_at: datetime


class ListingPage[T](BaseModel):
    items: list[T]
    after: str | None = None
    before: str | None = None


def _is_deleted_marker(value: str | None) -> bool:
    return value in ("[deleted]", "[removed]")


def _vote_state_from_likes(likes: Any) -> VoteState:
    # Reddit's `likes` field is true/false/null on posts+comments.
    if likes is True:
        return VoteState.UP
    if likes is False:
        return VoteState.DOWN
    return VoteState.NONE


def parse_reddit_item(
    raw: dict[str, Any],
    *,
    is_saved: bool = False,
    vote_state: VoteState | None = None,
) -> RedditItem:
    """Parse a t1 (comment) or t3 (link/post) Listing child into a RedditItem.

    Ref: https://github.com/reddit-archive/reddit/wiki/JSON (archived community
    wiki — best-effort, not official current docs; see docs/reddit-api-usage.md).
    """
    kind = raw.get("kind")
    data = raw.get("data")
    if not isinstance(data, dict):
        raise MalformedRecordError(f"item record missing 'data' object (kind={kind!r})")

    reddit_id = data.get("id")
    fullname = data.get("name")
    if not reddit_id or not fullname:
        raise MalformedRecordError("item record missing required id/name (fullname)")

    if kind == "t1":
        item_type = ItemType.COMMENT
        title = None
        body = data.get("body")
    elif kind == "t3":
        item_type = ItemType.POST
        title = data.get("title")
        body = data.get("selftext")
    else:
        # Unknown/unsupported kind — still parseable but flagged via title.
        item_type = ItemType.POST
        title = data.get("title")
        body = data.get("selftext") or data.get("body")

    author = data.get("author")
    subreddit_name = data.get("subreddit") or ""

    created_raw = data.get("created_utc")
    created_utc = (
        datetime.fromtimestamp(float(created_raw), tz=UTC)
        if created_raw is not None
        else datetime.now(tz=UTC)
    )

    now = datetime.now(tz=UTC)

    resolved_vote_state = (
        vote_state if vote_state is not None else _vote_state_from_likes(data.get("likes"))
    )

    is_deleted = (
        _is_deleted_marker(author)
        or _is_deleted_marker(body)
        or bool(data.get("removed_by_category"))
    )

    permalink = data.get("permalink")
    return RedditItem(
        reddit_id=reddit_id,
        fullname=fullname,
        item_type=item_type,
        title=title,
        body=body,
        subreddit_id=data.get("subreddit_id"),
        subreddit_name=subreddit_name,
        author=author,
        score=data.get("score"),
        created_utc=created_utc,
        permalink=("https://www.reddit.com" + permalink) if permalink else None,
        url=data.get("url"),
        is_saved=is_saved,
        vote_state=resolved_vote_state,
        is_deleted=is_deleted,
        first_seen_at=now,
        last_seen_at=now,
        last_fetched_at=now,
    )


def parse_subreddit(raw: dict[str, Any]) -> Subreddit:
    """Parse a t5 Listing child into a Subreddit.

    Ref: https://github.com/reddit-archive/reddit/wiki/JSON (archived community
    wiki — best-effort, not official current docs; see docs/reddit-api-usage.md).
    """
    kind = raw.get("kind")
    data = raw.get("data")
    if not isinstance(data, dict):
        raise MalformedRecordError(f"subreddit record missing 'data' object (kind={kind!r})")

    subreddit_id = data.get("id") or data.get("name")
    name = data.get("display_name")
    if not subreddit_id or not name:
        raise MalformedRecordError("subreddit record missing required id/display_name")

    now = datetime.now(tz=UTC)
    url = data.get("url")
    return Subreddit(
        subreddit_id=subreddit_id,
        name=name,
        title=data.get("title"),
        subscribers=data.get("subscribers"),
        over_18=bool(data.get("over18") or data.get("over_18") or False),
        public_description=data.get("public_description"),
        url=("https://www.reddit.com" + url) if url else None,
        first_seen_at=now,
        last_seen_at=now,
    )


__all__ = [
    "ItemType",
    "ListingPage",
    "MalformedRecordError",
    "RedditItem",
    "Subreddit",
    "VoteState",
    "parse_reddit_item",
    "parse_subreddit",
]
