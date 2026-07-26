# Privacy and retention

## Threat model

This is a local, single-user CLI. The relevant attacker model is **someone
with filesystem access to this machine** (a stolen laptop, a compromised
user account, another process running as the same OS user) — not a remote
attacker, since the tool makes no network calls except to `reddit.com` /
`oauth.reddit.com` and exposes no network service of its own (the OAuth
callback server binds only to `127.0.0.1` and shuts down after receiving the
redirect).

There is no telemetry: nothing is sent anywhere except Reddit's own API, and
only in direct response to a command the user ran.

## Token storage — known limitation

The OAuth token file (`REDDIT_TOKEN_PATH`, default
`~/.config/personal-reddit-search/token.json`) is written with `0600`
permissions (owner read/write only), but it is **not encrypted at rest**.
Anyone with read access to that file as the owning user (or root) can read
the access/refresh tokens. This is a deliberate, documented trade-off for
simplicity — an OS keychain integration would close this gap but is out of
scope for the current implementation.

## Data retention

The local SQLite database only holds what's needed for personal
retrieval/search: your saved posts/comments, upvoted posts/comments,
subscribed subreddits, and enough metadata (timestamps, scores, permalinks)
to make search and incremental sync useful.

### Deletion handling

When a resync observes that content is now deleted/removed (per the
heuristic in `docs/reddit-api-usage.md`), `Database.mark_deleted` is called:

- The **FTS-searchable text is purged immediately** (title/body/author are
  removed from the `items_fts` index), so deleted content stops showing up
  in search results right away.
- The **base `items` row is kept**, with `is_deleted=1` and its existing
  timestamps, so sync bookkeeping (checkpoints, idempotent upserts) stays
  consistent and the row doesn't get re-created from scratch on the next
  sync.

If you want that residual row (id + timestamps + `is_deleted` flag) gone
entirely, there is currently **no CLI command for a manual purge** — this is
noted as a natural follow-up (e.g. a `db purge --deleted` command), not yet
implemented.
