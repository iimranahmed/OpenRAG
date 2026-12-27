PG_TEST_URL ?= postgresql://postgres:test@localhost:55432/postgres

.PHONY: install test test-integration lint format typecheck up down api

install:
	python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"

test:
	.venv/bin/pytest -q

# Runs the pgvector tests against a throwaway container on port 55432.
test-integration:
	docker run -d --rm --name openrag-pg-test -e POSTGRES_PASSWORD=test -p 55432:5432 pgvector/pgvector:pg16
	until docker exec openrag-pg-test pg_isready -U postgres -q; do sleep 1; done; sleep 2
	OPENRAG_TEST_PG_URL=$(PG_TEST_URL) .venv/bin/pytest -q; status=$$?; docker stop openrag-pg-test; exit $$status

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
