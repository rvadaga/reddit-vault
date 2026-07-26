# Reddit API usage

This client uses Reddit's OAuth2 Data API. The primary reference used while
building this is the **archived community wiki**
(`github.com/reddit-archive/reddit/wiki/API` and
`.../wiki/OAuth2`) — this is not official, current documentation. If
behavior looks off, verify against `https://developers.reddit.com`.

## Endpoints used

| Endpoint | Purpose | Scope | Notes |
|---|---|---|---|
| `POST /api/v1/access_token` | Exchange auth code / refresh token | n/a (client credentials via HTTP Basic) | `duration=permanent` on the authorize request is required to get a `refresh_token` back. |
| `GET /api/v1/me` | Current user identity | `identity` | Used by `auth status` and to resolve the username for `/user/{username}/...` calls. |
| `GET /user/{username}/saved` | Saved posts + comments (interleaved t1/t3) | `history` | Paginated via `after` (fullname cursor), `limit` (max 100). |
| `GET /user/{username}/upvoted` | Upvoted posts + comments | `history` | Only works for the authenticated user themselves. |
| `GET /subreddits/mine/subscriber` | Subscribed subreddits | `mysubreddits` | Same `after`/`limit` cursor pattern, returns t5 children. |
| `GET /search` / `GET /r/{subreddit}/search` | Public post search | `read` | `q`, `sort`, `t` (time filter), `restrict_sr=1` when scoped to a subreddit. |
| `GET /subreddits/search` | Public subreddit search by name/topic | `read` | `q`, `after`. |

All authenticated requests go to `https://oauth.reddit.com`, carry
`Authorization: bearer <token>`, a descriptive `User-Agent`
(`<platform>:<app id>:<version> (by /u/<username>)`), and `raw_json=1` to
avoid HTML-entity-encoded text.

## Rate limiting

The client reads and logs `X-Ratelimit-Used` / `X-Ratelimit-Remaining` /
`X-Ratelimit-Reset` on every response (`RedditClient.last_rate_limit_info`)
and treats HTTP 429 as a `RateLimitError` that `sync.py` handles by sleeping
(using `Retry-After` / the response body's `retry_after` when present, else
a default) rather than treating it as a failure.

## Open questions / assumptions

1. **App-creation gating.** As of this writing (mid-2026), Reddit gates
   Data API app creation (including self-service `script`-type apps) behind
   an approval process (their "Responsible Builder Policy"). Whether
   self-service `script` app creation currently works varies by account;
   this project does **not** assume it has been approved for any particular
   account. See the README for the request process.
2. **Exact rate limit numbers.** The commonly cited free-tier limit for
   approved non-commercial OAuth apps is roughly **100 queries/minute,
   averaged over a 10-minute window**. This is documented here as an
   assumption based on community reporting, not a number verified as
   contractually guaranteed per app by Reddit. The client is defensive
   regardless — it reads and respects the actual rate-limit headers rather
   than hardcoding this number anywhere in logic.
3. **Deletion-signal semantics.** Reddit's API doesn't reliably distinguish
   "removed by a moderator," "deleted by the user," and "author account
   suspended" in a single, stable field. This client uses a heuristic: an
   item is treated as deleted/unavailable if `author == "[deleted]"`, or
   `body`/`selftext` is `"[deleted]"` or `"[removed]"`, or the response
   includes a truthy `removed_by_category`. This heuristic may misclassify
   edge cases and may need refinement as real-world data is observed (see
   `parse_reddit_item` in `src/personal_reddit_search/models.py`).
