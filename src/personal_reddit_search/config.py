"""Application settings, loaded from environment variables / .env."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="REDDIT_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    client_id: str = ""
    client_secret: SecretStr = SecretStr("")
    redirect_uri: str = "http://127.0.0.1:65010/callback"
    user_agent: str = "unknown:personal-reddit-search:0.1.0 (by /u/unknown)"
    token_path: Path = Path("~/.config/personal-reddit-search/token.json")
    database_path: Path = Path("~/.local/share/personal-reddit-search/reddit.db")

    @model_validator(mode="after")
    def _expand_paths(self) -> Settings:
        object.__setattr__(self, "token_path", self.token_path.expanduser())
        object.__setattr__(self, "database_path", self.database_path.expanduser())
        return self

    def require_credentials(self) -> None:
        """Raise an actionable error if OAuth client credentials are missing.

        Commands that don't need auth (e.g. --help, or purely local `search`)
        should not call this; commands that hit the network should call it
        early so the failure mode is a clear message, not a cryptic 401.
        """
        if not self.client_id or not self.client_secret.get_secret_value():
            raise ValueError(
                "REDDIT_CLIENT_ID and REDDIT_CLIENT_SECRET are not set. "
                "Copy .env.example to .env and fill in your Reddit app credentials "
                "(see README.md for how to create a Reddit OAuth client)."
            )


@lru_cache
def get_settings() -> Settings:
    return Settings()


__all__ = ["Settings", "get_settings"]
