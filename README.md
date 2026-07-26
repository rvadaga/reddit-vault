# personal-reddit-search

A private, single-user, non-commercial, read-only Reddit CLI client. It
authenticates via Reddit OAuth as one specific Reddit account, syncs that
account's saved posts/comments, upvoted posts/comments, and subscribed
subreddits into a local SQLite+FTS5 database, and supports local full-text
search plus public Reddit post/subreddit search.

This is a personal tool, built for one account, for personal use. It is not
a public service, not a bot, and not intended for redistribution as a
hosted product.

## Why the Data API, not Devvit

Reddit's [Devvit](https://developers.reddit.com/) platform is for building
apps that run *on* subreddits (moderation tools, subreddit-embedded
interactive posts, etc.) — it's the wrong tool for a personal client that
reads *your own account's* saved/upvoted history and subscriptions. This
project instead uses Reddit's Data API directly, via OAuth2 read-only
scopes (`identity`, `history`, `read`, `mysubreddits`), which is the correct
fit for "read my own account's data, locally, for my own search."

## Supported features

- OAuth2 authorization-code login for one Reddit account (`auth login`,
  `auth status`)
- Sync of saved posts/comments, upvoted posts/comments, and subscribed
  subreddits into a local SQLite database (`sync saved`, `sync upvoted`,
  `sync subreddits`, `sync all`, each with `--full` for a full resync)
- Local full-text search over synced data via SQLite FTS5 (`search`)
- Public Reddit post search (`reddit-search`) and subreddit search
  (`subreddit-search`)
- Local database stats (`db stats`)
- Incremental sync with resumable checkpoints, retry-with-backoff on
  transient errors, and rate-limit-aware backoff on HTTP 429

## Non-goals

This client explicitly does **not**:

- Post, vote, comment, message, or moderate — it holds no write scopes at
  all
- Scrape Reddit outside the official API
- Train or fine-tune any ML model on the synced data
- Run as a public service or be exposed to the network (the OAuth callback
  server binds to `127.0.0.1` only)
- Redistribute Reddit content anywhere
- Support multiple accounts — it's built for exactly one authenticated
  account at a time

## Prerequisites

- A Reddit account
- Python (managed via `uv` — see below; the system Python does not need to
  satisfy the `>=3.12` requirement itself)
- [`uv`](https://docs.astral.sh/uv/)

## Requesting Reddit API access

As of mid-2026, Reddit gates Data API app creation — including self-service
`script`-type apps — behind an approval process under their
[Responsible Builder Policy](https://support.reddithelp.com/hc/en-us/articles/documenting-api-access).
**This README does not claim that Reddit has approved this application for
any account.** Depending on your account, self-service app creation at
`reddit.com/prefs/apps` may or may not work. If it doesn't, you'll need to
file a request via
[Reddit's support request form](https://support.reddithelp.com/hc/requests/new)
before you can create an OAuth client for this project.

## Creating an OAuth client

1. Go to <https://www.reddit.com/prefs/apps> (once your account has access
   per the above).
2. Click "create app" / "create another app."
3. Choose type **script**.
4. Set the redirect URI to exactly match `REDDIT_REDIRECT_URI` in your
   `.env` (default: `http://127.0.0.1:65010/callback`).
5. Note the client ID (under the app name) and client secret.

## Required scopes

| Scope | Reason |
|---|---|
| `identity` | Look up the authenticated username (`/api/v1/me`), used by `auth status` and to resolve `/user/{username}/...` calls. |
| `history` | Read saved and upvoted posts/comments. |
| `read` | Public post/subreddit search. |
| `mysubreddits` | List subscribed subreddits. |

No write scopes are requested.

## Configuration

```bash
cp .env.example .env
# then edit .env: REDDIT_CLIENT_ID, REDDIT_CLIENT_SECRET, REDDIT_USER_AGENT (include your Reddit username)
```

## Local development

See [`docs/development.md`](docs/development.md) for `uv sync`, linting,
type checking, and running tests.

## Authentication

```bash
uv run reddit-search auth login
```

This opens (or prints, if it can't open a browser) the Reddit authorization
URL, starts a local callback server on `127.0.0.1`, and stores the resulting
token at `REDDIT_TOKEN_PATH`.

## Synchronization

```bash
uv run reddit-search sync all
# or individually:
uv run reddit-search sync saved
uv run reddit-search sync upvoted
uv run reddit-search sync subreddits

# force a full resync instead of incremental:
uv run reddit-search sync saved --full
```

## Search examples

```bash
# local full-text search over your synced saved/upvoted items
uv run reddit-search search "rust async runtime"
uv run reddit-search search '"exact phrase match"' --source saved --type post
uv run reddit-search search "sqlite fts5" --subreddit rust --sort created --limit 10

# public Reddit post search
uv run reddit-search reddit-search "local llm inference" --sort top --time month

# public subreddit search
uv run reddit-search subreddit-search "self hosting"
```

## Privacy and retention

See [`docs/privacy-and-retention.md`](docs/privacy-and-retention.md) for the
threat model, token storage limitations, and how deleted/removed content is
handled locally.

## Known limitations

- Reddit's Data API app-creation process may be gated for your account (see
  above) — this project can't work around that.
- The OAuth token file is stored with restrictive filesystem permissions
  (`0600`) but is not encrypted at rest.
- Deletion/removal detection is heuristic (based on `[deleted]`/`[removed]`
  markers), not a guaranteed API signal — see `docs/reddit-api-usage.md`.
- No semantic/embeddings-based search yet — `SearchBackend` is a Protocol
  specifically so that could be added later without touching `cli.py` or
  `sync.py`.
- Single-account only; no multi-account support.

## Project status

Early / vertical-slice implementation. The full path — `auth login` →
`sync saved` / `sync upvoted` / `sync subreddits` / `sync all` → local
SQLite+FTS5 storage → `search` — is implemented and covered by tests, as are
public `reddit-search` and `subreddit-search`. No manual purge command
exists yet (see privacy doc); no semantic search backend exists yet.
