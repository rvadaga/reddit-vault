# Architecture

## Layering

- **`oauth.py` / `reddit_client.py` — network edge.** `oauth.py` implements the
  OAuth2 authorization-code flow (authorize URL, local callback receiver,
  token exchange/refresh, on-disk token storage). `reddit_client.py` wraps
  `httpx` for the small set of Reddit Data API endpoints this project uses,
  translating HTTP status codes into typed exceptions and parsing the
  "Listing" envelope into domain models. Neither module knows about SQLite.
- **`database.py` — persistence.** Owns the SQLite connection, migrations,
  upsert/query logic, and the FTS5 index. Knows nothing about HTTP or OAuth.
- **`sync.py` — orchestration.** Pages through listings via `reddit_client`,
  upserts into `database`, manages checkpoints/retries/rate-limit backoff.
  This is the only layer that talks to both the network edge and the
  database.
- **`search.py` — query layer.** Defines a `SearchBackend` Protocol and one
  implementation (`FTS5SearchBackend`) on top of `database.py`. Semantic
  search is not implemented; `SearchBackend` is structured as a Protocol so
  an embeddings-based backend could be added later without changing
  `cli.py` or `sync.py`.
- **`cli.py` — presentation.** Typer commands wire the above together and
  format output as plain text.

## FTS5 design

`items_fts` is a **standalone FTS5 table** (no `content=` linkage, no sync
triggers), kept in sync manually by `Database.upsert_item` /
`Database.mark_deleted`: every upsert deletes then re-inserts the FTS row for
that `reddit_id`, and `mark_deleted` deletes the FTS row while leaving the
base `items` row (with `is_deleted=1`) in place.

This was chosen over a `content='items'`-linked table with `INSERT`/`UPDATE`/
`DELETE` triggers because at personal-account scale (thousands, not millions,
of rows) the trigger-linked approach's benefit — avoiding a duplicated copy
of the indexed text — isn't worth the added complexity of keeping trigger
definitions in sync with the schema. The standalone table is simpler to
reason about and is exactly what's synced explicitly in `database.py`.

## Full-resync reconciliation strategy

`sync.full_resync(source, db)` clears the stored checkpoint for a source so
the next sync starts paging from the beginning. It does **not** delete
existing rows — upserts naturally reconcile most fields (score, body edits,
etc.) as they're re-observed.

The one field that needs explicit reconciliation is `is_saved` for the
`saved` source: an item that was previously saved but has since been
unsaved on Reddit will simply not appear in a fresh listing, so nothing
would ever clear its `is_saved` flag. `sync.full_resync_saved` handles this
by collecting every `reddit_id` observed during the full resync and calling
`Database.unset_saved_except(seen_ids)` once the listing is exhausted,
clearing `is_saved` on any row that's still flagged saved but wasn't seen in
this run. `upvoted` and `subreddits` full-resyncs currently reuse the plain
incremental sync functions after clearing their checkpoints — Reddit's
`/upvoted` and `/subreddits/mine/subscriber` endpoints don't have an
equivalent "silently vanished" case that matters for this project's use, so
no analogous reconciliation step was added for them. This is a deliberate
simplification; if unvoting reconciliation turns out to matter in practice,
the same `unset_saved_except`-style pattern could be added for vote state.
