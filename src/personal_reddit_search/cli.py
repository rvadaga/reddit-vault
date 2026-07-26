"""Typer CLI entry point for personal-reddit-search."""

from __future__ import annotations

import logging
import webbrowser
from datetime import UTC, datetime

import typer

from . import oauth, sync
from .config import Settings, get_settings
from .database import Database
from .logging_config import configure_logging
from .models import ItemType
from .reddit_client import RedditAPIError, RedditClient
from .search import FTS5SearchBackend

app = typer.Typer(help="Private, single-user, read-only Reddit CLI client.", no_args_is_help=True)
auth_app = typer.Typer(help="Manage OAuth authentication.")
sync_app = typer.Typer(help="Sync your Reddit account data into the local database.")
db_app = typer.Typer(help="Local database utilities.")
app.add_typer(auth_app, name="auth")
app.add_typer(sync_app, name="sync")
app.add_typer(db_app, name="db")

logger = logging.getLogger(__name__)

REQUIRED_SCOPES = ["identity", "history", "read", "mysubreddits"]


@app.callback()
def main(verbose: bool = typer.Option(False, "--verbose", help="Enable debug logging.")) -> None:
    configure_logging(level=logging.DEBUG if verbose else logging.INFO)


def _token_store(settings: Settings) -> oauth.TokenStore:
    return oauth.TokenStore(settings.token_path)


def _make_client(settings: Settings) -> RedditClient:
    store = _token_store(settings)

    def token_provider() -> str:
        tokenset = oauth.ensure_valid_token(settings, store)
        return tokenset.access_token.get_secret_value()

    return RedditClient(settings, token_provider)


def _authenticated_username(settings: Settings, client: RedditClient) -> str:
    me = client.get_current_user()
    username = me.get("name")
    if not username:
        raise typer.Exit(code=1)
    return str(username)


@auth_app.command("login")
def auth_login() -> None:
    """Run the OAuth authorization-code flow and store the resulting token."""
    settings = get_settings()
    try:
        settings.require_credentials()
    except ValueError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    state = oauth.generate_state()
    url = oauth.build_authorize_url(settings, state, REQUIRED_SCOPES)

    typer.echo("Open this URL in your browser to authorize this app:")
    typer.echo(url)
    webbrowser.open(url)

    typer.echo("Waiting for the OAuth redirect on 127.0.0.1 ...")
    try:
        code = oauth.receive_authorization_callback(settings, state)
        tokenset = oauth.exchange_code_for_tokens(settings, code, settings.redirect_uri)
    except oauth.OAuthStateMismatchError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    except oauth.TokenExchangeError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    store = _token_store(settings)
    store.save(tokenset)
    masked = tokenset.access_token.get_secret_value()[:6]
    typer.echo(f"Authenticated. Token stored at {settings.token_path} (starts with {masked}...).")


@auth_app.command("status")
def auth_status() -> None:
    """Show whether a token is stored, whether it's expired, and the authenticated user."""
    settings = get_settings()
    store = _token_store(settings)
    tokenset = store.load()

    if tokenset is None:
        typer.echo("Not authenticated. Run `reddit-search auth login`.")
        raise typer.Exit(code=1)

    expired = datetime.now(tz=UTC) >= tokenset.expires_at
    typer.echo(f"Token stored at: {settings.token_path}")
    validity = "expired" if expired else "valid"
    typer.echo(f"Expires at: {tokenset.expires_at.isoformat()} ({validity})")
    typer.echo(f"Scopes: {tokenset.scope}")

    try:
        settings.require_credentials()
        client = _make_client(settings)
        me = client.get_current_user()
        typer.echo(f"Authenticated as: /u/{me.get('name')}")
    except Exception as exc:
        typer.echo(f"Could not verify identity: {exc}", err=True)


def _require_client_and_username(settings: Settings) -> tuple[RedditClient, str]:
    settings.require_credentials()
    client = _make_client(settings)
    username = _authenticated_username(settings, client)
    return client, username


@sync_app.command("saved")
def sync_saved_cmd(full: bool = typer.Option(False, "--full", help="Full resync.")) -> None:
    settings = get_settings()
    with Database(settings.database_path) as db:
        db.apply_migrations()
        try:
            client, username = _require_client_and_username(settings)
        except (ValueError, oauth.NotAuthenticatedError, RedditAPIError) as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(code=1) from exc
        with client:
            n = (
                sync.full_resync_saved(client, db, username)
                if full
                else sync.sync_saved(client, db, username)
            )
    typer.echo(f"Synced {n} saved item(s).")


@sync_app.command("upvoted")
def sync_upvoted_cmd(full: bool = typer.Option(False, "--full", help="Full resync.")) -> None:
    settings = get_settings()
    with Database(settings.database_path) as db:
        db.apply_migrations()
        try:
            client, username = _require_client_and_username(settings)
        except (ValueError, oauth.NotAuthenticatedError, RedditAPIError) as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(code=1) from exc
        with client:
            n = (
                sync.full_resync_upvoted(client, db, username)
                if full
                else sync.sync_upvoted(client, db, username)
            )
    typer.echo(f"Synced {n} upvoted item(s).")


@sync_app.command("subreddits")
def sync_subreddits_cmd(full: bool = typer.Option(False, "--full", help="Full resync.")) -> None:
    settings = get_settings()
    with Database(settings.database_path) as db:
        db.apply_migrations()
        try:
            settings.require_credentials()
            client = _make_client(settings)
        except (ValueError, oauth.NotAuthenticatedError, RedditAPIError) as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(code=1) from exc
        with client:
            n = (
                sync.full_resync_subreddits(client, db)
                if full
                else sync.sync_subreddits(client, db)
            )
    typer.echo(f"Synced {n} subscribed subreddit(s).")


@sync_app.command("all")
def sync_all_cmd(full: bool = typer.Option(False, "--full", help="Full resync.")) -> None:
    settings = get_settings()
    with Database(settings.database_path) as db:
        db.apply_migrations()
        try:
            client, username = _require_client_and_username(settings)
        except (ValueError, oauth.NotAuthenticatedError, RedditAPIError) as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(code=1) from exc
        with client:
            if full:
                results = {
                    "saved": sync.full_resync_saved(client, db, username),
                    "upvoted": sync.full_resync_upvoted(client, db, username),
                    "subreddits": sync.full_resync_subreddits(client, db),
                }
            else:
                results = sync.sync_all(client, db, username)
    for source, n in results.items():
        typer.echo(f"{source}: {n} item(s) synced")


@app.command("search")
def search_cmd(
    query: str,
    source: str | None = typer.Option(None, "--source", help="saved|upvoted"),
    item_type: str | None = typer.Option(None, "--type", help="post|comment"),
    subreddit: str | None = typer.Option(None, "--subreddit"),
    sort: str = typer.Option("relevance", "--sort", help="relevance|created"),
    limit: int = typer.Option(25, "--limit"),
) -> None:
    """Search your locally synced saved/upvoted items."""
    settings = get_settings()
    with Database(settings.database_path) as db:
        db.apply_migrations()
        backend = FTS5SearchBackend(db)
        types = [ItemType(item_type)] if item_type else None
        sources = [source] if source else None
        results = backend.search(
            query,
            item_types=types,
            sources=sources,
            subreddit=subreddit,
            sort="created" if sort == "created" else "relevance",
            limit=limit,
        )
    if not results:
        typer.echo("No results.")
        return
    for item in results:
        _print_item(item)


@app.command("reddit-search")
def reddit_search_cmd(
    query: str,
    subreddit: str | None = typer.Option(None, "--subreddit"),
    sort: str | None = typer.Option(None, "--sort"),
    time: str | None = typer.Option(None, "--time"),
    limit: int = typer.Option(25, "--limit"),
) -> None:
    """Search public Reddit posts (network call, no auth to your saved data required)."""
    settings = get_settings()
    try:
        settings.require_credentials()
        client = _make_client(settings)
    except (ValueError, oauth.NotAuthenticatedError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    with client:
        page = client.search_posts(
            query, subreddit=subreddit, sort=sort, time_filter=time, limit=limit
        )
    if not page.items:
        typer.echo("No results.")
        return
    for item in page.items:
        _print_item(item)


@app.command("subreddit-search")
def subreddit_search_cmd(
    query: str,
    limit: int = typer.Option(25, "--limit"),
) -> None:
    """Search public subreddits by name/topic."""
    settings = get_settings()
    try:
        settings.require_credentials()
        client = _make_client(settings)
    except (ValueError, oauth.NotAuthenticatedError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    with client:
        page = client.search_subreddits(query, limit=limit)
    if not page.items:
        typer.echo("No results.")
        return
    for sub in page.items:
        typer.echo(f"r/{sub.name}  subscribers={sub.subscribers}  {sub.title or ''}")


@db_app.command("stats")
def db_stats_cmd() -> None:
    """Print local database statistics."""
    settings = get_settings()
    with Database(settings.database_path) as db:
        db.apply_migrations()
        stats = db.stats()
    typer.echo(f"Database: {settings.database_path} ({stats['db_size_bytes']} bytes)")
    typer.echo(f"Items by type: {stats['items_by_type']}")
    typer.echo(f"Saved: {stats['saved_count']}")
    typer.echo(f"Upvoted: {stats['upvoted_count']}")
    typer.echo(f"Subreddits: {stats['subreddit_count']}")
    typer.echo(f"Deleted (tombstoned): {stats['deleted_count']}")
    typer.echo(f"Last sync: {stats['last_sync']}")


def _print_item(item: object) -> None:
    from .models import RedditItem

    assert isinstance(item, RedditItem)
    label = item.title or (item.body or "")[:80]
    typer.echo(
        f"[{item.item_type.value}] r/{item.subreddit_name} "
        f"score={item.score} saved={item.is_saved} vote={item.vote_state.value} "
        f"{label}"
    )
    if item.permalink:
        typer.echo(f"    {item.permalink}")


if __name__ == "__main__":
    app()
