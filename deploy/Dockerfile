FROM python:3.12-slim

WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml README.md ./
COPY src ./src
# The anthropic extra stays installed although local models are the default (spec 014):
# switching llm.provider to anthropic then needs only openrag.yaml and .env, no rebuild.
RUN pip install --no-cache-dir ".[postgres,anthropic]"

RUN useradd --create-home openrag
USER openrag

EXPOSE 8000
CMD ["uvicorn", "openrag.api.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
