# Contract: `POST /v1/query`

## Request

```http
POST /v1/query
Content-Type: application/json
X-OpenRAG-User: alice            # dev-mode identity (until #4)
X-OpenRAG-Groups: eng

{"question": "What is our retry policy for gateway timeouts?", "sources": ["local-docs"]}
```

## 200: answer

```json
{
  "answer": "Gateway timeouts are retried with exponential backoff [1].",
  "citations": [
    {"id": 1, "document_id": "local-docs:payments.md", "title": "payments.md",
     "source": "files", "url": "file:///docs/payments.md"}
  ],
  "latency_ms": 2140
}
```

## 200: no answer found

```json
{"answer": "I couldn't find an answer to that in the sources available to you.",
 "citations": [], "latency_ms": 35}
```

## Errors

| Status | When | `detail` (essence) |
|---|---|---|
| 400 | `stream: true` | Streaming is not supported yet; retry without `stream` (#30). |
| 400 | unknown source in `sources` | Unknown source(s): `<names>`. |
| 422 | empty or >2,000-character question | validation error |
| 422 | model declined (after fallbacks) | The language model declined to answer this question. |
| 502 | provider error or unreachable | The language model provider failed; try again. |
| 502 | the answer was cut off (length limit) or empty | The answer was cut off before it finished; raise `llm.max_tokens` and retry. |
| 502 | the model stopped early for another reason (context window full, content filter, …) | A message naming the reason, e.g. "The answer was cut off: the question and passages are too long for the model; …". |
| 503 | no credentials, credentials rejected, or rate limited | Language model not configured: set `ANTHROPIC_API_KEY` (or run `ant auth login`) / provider busy. |
| 504 | provider timeout | The language model did not respond in time. |

Errors never include a partial answer.

## Guarantees

- Only passages the caller may see are sent to the model (ADR 0002, spec US2).
- Every `[n]` in `answer` has exactly one citation with `id == n`, and every citation is
  referenced; citations only name documents whose passages were sent.
