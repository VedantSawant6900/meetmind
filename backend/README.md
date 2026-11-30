# MeetMind backend

Two parts: every AI model connection behind one class, and the pilot fact-checker.

## Models

All connections live in `meetmind_checker/models.py`. The model name decides which company is called:

```python
models = Models()
models.complete(messages, model="claude-haiku-5-5")
models.complete(messages, model="deepseek-flash")
```

To switch the whole app, copy `.env.example` to `.env`, set `LLM_MODEL` and that company's key, and
restart the backend. Settings in the app can pick a different model for one browser session.

To add a model, add a line to `MODELS`. To add a company with an OpenAI-style API, add a line to
`PROVIDERS`. Unlisted models work as `provider:model`, for example
`openrouter:mistralai/mistral-large`.

Start the API that the Next.js app calls:

```bash
uv run uvicorn meetmind_checker.server:app --port 8000
```

## Fact-checker (pilot)

Checks a sentence said in a meeting against a codebase. It answers `supported`, `contradicted` or
`not_found`, and must quote a real line of code or docs for the first two. If the quote is not in the
repository, the answer is dropped to `not_found`.

This pilot answers one question: is that accurate enough to build the live app on?

## Run it

Needs [uv](https://docs.astral.sh/uv/). The benchmark repositories are cloned into `.repos/` on first use.

```bash
uv run pytest                             # tests
uv run python -m evals.run --search-only  # keyword search alone, no API key
uv run python -m evals.run --smoke 5      # 10 claims, about 40 requests
uv run python -m evals.run                # all 60 claims, about 240 requests
```

The last two need a key in `backend/.env`, which is gitignored. Add `--model claude-haiku-5-5` to
compare models on the same claims. Replies are cached per model, so a run stopped by a rate limit
continues where it left off.

## The benchmark

60 claims in `evals/claims.jsonl`, 30 each about `tenacity` (Python) and `ky` (TypeScript), both
pinned to a commit in `evals/repos.json`.

| Kind | Label | Count | Meaning |
|---|---|---|---|
| `true` | supported | 20 | True of the current code |
| `altered` | contradicted | 14 | A true fact made false |
| `stale` | contradicted | 10 | True of an older version, false now |
| `absent` | not_found | 16 | The repository cannot settle it |

Each run first checks that every evidence quote exists in the pinned code. For stale claims it also
checks that the old line is in the old version and that today's evidence was not.

Three systems are compared: `memory` (the model without any code), `keyword` (search with the sentence
itself) and `meetmind` (the model writes code-like searches first).

## The bar

Set in `evals/score.py` before any model was run:

- at least 85% of `contradicted` alerts are right
- at least 50% of contradictions are caught
- at least 5 more claims right than `keyword`

## Limits

- 60 claims give a go/no-go signal, not a precise score. Read the 95% ranges.
- The claims and labels were written by an AI and need a human review.
- The claims are clean text, not real speech or transcripts with errors.
- Once prompts are tuned on these claims they are a development set. A final result needs new
  claims from repositories that were never looked at.
- Tests in the benchmark repositories are not searched.
