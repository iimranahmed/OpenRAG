# Quickstart: Search Page Served by the API

```bash
make up                      # or: uvicorn/`openrag serve`
# open http://localhost:8000/
```

1. Type a question in the search box.
2. Optionally fill user / groups (dev-mode identity; empty = anonymous → public only).
3. Results show title, snippet, score and a document link.

Notes:
- The page only calls `POST /v1/search`; permissions are whatever that returns.
- Content is shown as plain text, never rendered as HTML.
- `/docs` (interactive API docs) and `/v1/*` are unchanged.

Tests:

```bash
pytest -q tests/test_api.py -k search_page
```
