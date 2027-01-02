PG_TEST_URL ?= postgresql://postgres:test@localhost:55432/postgres

.PHONY: install test test-integration lint format typecheck up down logs api bench-keyword

install:
	python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"

test:
	.venv/bin/pytest -q

# Runs the pgvector tests against a throwaway container on port 55432.
test-integration:
	docker run -d --rm --name openrag-pg-test -e POSTGRES_PASSWORD=test -p 55432:5432 pgvector/pgvector:pg16
	until docker exec openrag-pg-test pg_isready -U postgres -q; do sleep 1; done; sleep 2
	OPENRAG_TEST_PG_URL=$(PG_TEST_URL) .venv/bin/pytest -q; status=$$?; docker stop openrag-pg-test; exit $$status

# Keyword search benchmark (spec 015). Needs OPENRAG_BENCH_PG_URL pointing at a
# throwaway Postgres with pgvector; e.g. make bench-keyword CHUNKS=1000000 JSON=after.json
CHUNKS ?= 100000
bench-keyword:
	@test -n "$$OPENRAG_BENCH_PG_URL" || { echo "Set OPENRAG_BENCH_PG_URL to a throwaway Postgres"; exit 2; }
	.venv/bin/python -m benchmarks.keyword_search --chunks $(CHUNKS) $(if $(JSON),--json $(JSON)) $(ARGS)

lint:
	.venv/bin/ruff check src tests benchmarks

format:
	.venv/bin/ruff format src tests benchmarks && .venv/bin/ruff check --fix src tests benchmarks

typecheck:
	.venv/bin/mypy src benchmarks

COMPOSE = docker compose -f deploy/docker-compose.yml

# Creates .env and openrag.yaml from the examples if missing, then builds and starts.
up:
	@test -f .env || cp .env.example .env
	@test -f openrag.yaml || cp openrag.yaml.example openrag.yaml
	$(COMPOSE) up -d --build --wait

down:
	$(COMPOSE) down

logs:
	$(COMPOSE) logs -f api

api:
	.venv/bin/uvicorn openrag.api.app:create_app --factory --reload --port 8000
