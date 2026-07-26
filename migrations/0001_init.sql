-- Initial schema for personal-reddit-search.
--
-- FTS5 design: `items_fts` is a standalone (external content-less) FTS5 table
-- kept in sync manually by database.py on upsert/mark_deleted, rather than a
-- content='items' linked table with triggers. See docs/architecture.md for
-- why this simpler design was chosen over the trigger-linked approach.

CREATE TABLE IF NOT EXISTS items (
    reddit_id TEXT PRIMARY KEY,
    fullname TEXT UNIQUE,
    item_type TEXT NOT NULL,
    title TEXT,
    body TEXT,
    subreddit_id TEXT,
    subreddit_name TEXT,
    author TEXT,
    score INTEGER,
    created_utc TEXT,
    permalink TEXT,
    url TEXT,
    is_saved INTEGER NOT NULL DEFAULT 0,
    vote_state TEXT NOT NULL DEFAULT 'unknown',
    is_deleted INTEGER NOT NULL DEFAULT 0,
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    last_fetched_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS subreddits (
    subreddit_id TEXT PRIMARY KEY,
    name TEXT UNIQUE,
    title TEXT,
    subscribers INTEGER,
    over_18 INTEGER NOT NULL DEFAULT 0,
    public_description TEXT,
    url TEXT,
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sync_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL,
    items_upserted INTEGER NOT NULL DEFAULT 0,
    error TEXT
);

CREATE TABLE IF NOT EXISTS checkpoints (
    source TEXT PRIMARY KEY,
    after_cursor TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS schema_migrations (
    version TEXT PRIMARY KEY,
    applied_at TEXT NOT NULL
);

CREATE VIRTUAL TABLE IF NOT EXISTS items_fts USING fts5(
    reddit_id UNINDEXED,
    title,
    body,
    subreddit_name,
    author
);
