.PHONY: bootstrap config setup demo test lint check extract transform run backfill publish publish-dry app

setup:
	uv sync --locked --group dev

demo:
	uv run shotlab demo --launch

test:
	uv run pytest --cov=shotlab --cov-report=term-missing

lint:
	uv run ruff check src app tests
	uv run ruff format --check src app tests
	uv run mypy src/shotlab/transform src/shotlab/load

check:
	uv run shotlab check

extract:
	uv run shotlab extract

transform:
	uv run shotlab transform

run:
	uv run shotlab run

backfill:
	uv run shotlab backfill

bootstrap:
	uv run shotlab bootstrap --publish

config:
	uv run shotlab config

publish-dry:
	uv run shotlab publish --dry-run

publish:
	uv run shotlab run --publish

app:
	uv run shotlab app
