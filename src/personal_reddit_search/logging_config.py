"""Logging setup, including redaction of secret-shaped values from log records."""

from __future__ import annotations

import logging
import re

_BEARER_RE = re.compile(r"bearer\s+[A-Za-z0-9._\-]+", re.IGNORECASE)
_REFRESH_TOKEN_RE = re.compile(r"refresh_token[=:]\s*[A-Za-z0-9._\-]+", re.IGNORECASE)
_CLIENT_SECRET_RE = re.compile(r"client_secret[=:]\s*[A-Za-z0-9._\-]+", re.IGNORECASE)
_ACCESS_TOKEN_RE = re.compile(r"access_token[=:]\s*[A-Za-z0-9._\-]+", re.IGNORECASE)


class SecretRedactionFilter(logging.Filter):
    """Redacts bearer tokens, refresh tokens, and client_secret values from log records."""

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        redacted = _redact(message)
        if redacted != message:
            record.msg = redacted
            record.args = ()
        return True


def _redact(text: str) -> str:
    text = _BEARER_RE.sub("bearer ...redacted...", text)
    text = _REFRESH_TOKEN_RE.sub("refresh_token=...redacted...", text)
    text = _CLIENT_SECRET_RE.sub("client_secret=...redacted...", text)
    text = _ACCESS_TOKEN_RE.sub("access_token=...redacted...", text)
    return text


def configure_logging(level: int = logging.INFO) -> None:
    root = logging.getLogger()
    root.setLevel(level)

    for handler in list(root.handlers):
        root.removeHandler(handler)

    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    handler.addFilter(SecretRedactionFilter())
    root.addHandler(handler)


__all__ = ["SecretRedactionFilter", "configure_logging"]
