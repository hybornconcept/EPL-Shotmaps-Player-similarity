# Contributing to shotlab

## Setup

```bash
uv sync --locked --group dev
uv run pre-commit install
```

## Checks before opening a PR

```bash
make lint
make test
```

Keep raw third-party payloads, secrets (`.env`, service-account keys), and `docs/reference/`
images out of git.
