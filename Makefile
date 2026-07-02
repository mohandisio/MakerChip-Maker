# Makerchip Generator — dev targets. Requires uv (brew install uv).

.PHONY: sync run test lint fmt check

sync:            ## resolve/refresh .venv from pyproject + uv.lock
	uv sync

run:             ## start the app (Stage 4+)
	uv run flask --app app run --debug

test:
	uv run pytest

lint:
	uv run ruff check .

fmt:
	uv run ruff format .

check: fmt lint test   ## pre-commit gate
