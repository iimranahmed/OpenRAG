.PHONY: install test lint format typecheck up down api

install:
	python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"

test:
	.venv/bin/pytest -q

lint:
	.venv/bin/ruff check src tests

format:
	.venv/bin/ruff format src tests && .venv/bin/ruff check --fix src tests

typecheck:
	.venv/bin/mypy src

up:
	docker compose -f deploy/docker-compose.yml up -d

down:
	docker compose -f deploy/docker-compose.yml down

api:
	.venv/bin/uvicorn openrag.api.app:app --reload --port 8000
