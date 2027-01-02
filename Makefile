PG_TEST_URL ?= postgresql://postgres:test@localhost:55432/postgres

.PHONY: help install models test test-integration lint format typecheck up down logs api

# Ollama serves the default models (spec 014). Override with OLLAMA=/path/to/ollama.
OLLAMA ?= $(or $(OLLAMA_BIN),$(shell command -v ollama 2>/dev/null))
OLLAMA_CONTEXT_LENGTH ?= 16384

help:
	@echo "make install           create .venv and install OpenRAG with dev tools"
	@echo "make models            pull the local models openrag.yaml uses (needs Ollama running)"
	@echo "make up | down | logs  run Postgres + the API in Docker"
	@echo "make api               run the API on the host (port 8000)"
	@echo "make test | test-integration | lint | format | typecheck"

install:
	python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"

# First-time setup for the local models: install hints, or pull what openrag.yaml uses.
models:
	@if [ -z "$(OLLAMA)" ]; then \
	  echo "Ollama is not installed. Get it from https://ollama.com/download:"; \
	  echo "  macOS:   the Ollama app, or the ollama-darwin.tgz release archive unpacked into"; \
	  echo "           a folder of yours (no Homebrew or admin rights needed)"; \
	  echo "  Linux:   the release archive, or the install script (needs admin rights)"; \
	  echo "  Windows: the Ollama installer"; \
	  echo "Then start it and run make models again (OLLAMA=/path/to/ollama if not on PATH)."; \
	  exit 1; \
	fi
	@"$(OLLAMA)" list >/dev/null 2>&1 || { \
	  echo "Ollama isn't running. Start it with a $(OLLAMA_CONTEXT_LENGTH)-token context window:"; \
	  echo "  OLLAMA_CONTEXT_LENGTH=$(OLLAMA_CONTEXT_LENGTH) $(OLLAMA) serve"; \
	  echo "(or set OLLAMA_CONTEXT_LENGTH for the Ollama app and restart it), then run make models."; \
	  exit 1; }
	@for m in $$(.venv/bin/openrag models); do echo "Pulling $$m"; "$(OLLAMA)" pull "$$m" || exit 1; done
	@echo "Done. Keep Ollama running with OLLAMA_CONTEXT_LENGTH=$(OLLAMA_CONTEXT_LENGTH) (llm.context_tokens)."
	@echo "CPU-only machines take about a minute per answer; llm.timeout_seconds is 300 by default."
	@echo "Linux + Docker: also set OLLAMA_HOST=0.0.0.0 so the API container can reach Ollama."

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
