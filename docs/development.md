# Development

This project uses [`uv`](https://docs.astral.sh/uv/) for environment and
dependency management.

```bash
# Install dependencies (creates .venv, resolves uv.lock)
uv sync

# Lint
uv run ruff check .

# Format check / auto-format
uv run ruff format --check .
uv run ruff format .

# Type check
uv run mypy src

# Run the test suite (no network access, no real credentials required)
uv run pytest

# Run the CLI
uv run reddit-search --help
```

All tests mock Reddit's HTTP API with [`respx`](https://lundberg.github.io/respx/)
against synthetic fixture data in `tests/conftest.py` — no real Reddit
account or network access is needed to run the suite.
