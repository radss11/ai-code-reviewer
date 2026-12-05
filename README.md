# CodePulse: AI Code Review

Paste a GitHub pull request URL and get an AI code review that streams into the browser file by file.

Backend: FastAPI + PostgreSQL. Frontend: React (Vite) served by nginx. LLM: Google Gemini (free tier).

## How it works

```
Browser ──POST /review──▶ FastAPI ──▶ jobs table (Postgres)
   ▲                                      │  claimed with SELECT ... FOR UPDATE SKIP LOCKED
   │                                      ▼
   └──── WebSocket /ws/{pr_id} ◀── reviews table ◀── worker (asyncio task in the API process)
          (polls Postgres, replays          │
           saved results on reconnect)      ├─ fetch PR files (GitHub API)
                                            ├─ filter lockfiles, minified, vendored, binary files
                                            ├─ cache lookup (sha256 of model + prompt version + diff)
                                            ├─ batch remaining files into one Gemini request
                                            └─ stream the response, save each file's review as it completes
```

- **Queue:** a Postgres `jobs` table. One active job per PR; workers claim jobs with `FOR UPDATE SKIP LOCKED`.
- **Streaming:** the worker saves each file's review as soon as its JSON object completes. The WebSocket reads from Postgres, so a page refresh replays everything.
- **Quota handling:** the free Gemini tier has a small daily request limit. The app batches files into one request, caches results by diff hash, counts requests per day (Pacific time, matching Gemini's reset), and parks jobs as `waiting_quota` until the reset instead of failing.
- **Mock mode:** `MOCK_LLM=true` runs the whole pipeline with zero Gemini requests, for development and tests.

See [DECISIONS.md](DECISIONS.md) for why this design replaced the original Kafka/Celery/Redis version.

## Run it

Requirements: Docker Desktop, a GitHub token, a Gemini API key.

1. Create `.env` in the project root:
   ```
   API_KEY=choose-a-random-secret
   GEMINI_API_KEY=your-gemini-key
   GITHUB_TOKEN=your-github-fine-grained-token
   DATABASE_URL=postgresql://postgres:postgres@postgres:5432/code_review
   GEMINI_MODEL=gemini-2.5-flash-lite
   GEMINI_DAILY_LIMIT=15
   MOCK_LLM=false
   ```
   The GitHub token needs read access to pull requests (public repos work with a read-only token).
2. Start everything:
   ```
   docker compose up --build
   ```
3. Open http://localhost:3000, enter the API key if asked, paste a PR URL such as `https://github.com/owner/repo/pull/123`, and click Review.

Set `MOCK_LLM=true` to try the UI without spending Gemini requests.

## API

All endpoints except `/` need the header `x-api-key`.

| Method | Path | Purpose |
|---|---|---|
| POST | `/review` | Body `{"pr_url": "..."}`. Queues a review and returns `pr_id` and `job_id`. |
| GET | `/history` | All stored file reviews. |
| GET | `/history/{pr_id}` | Stored reviews for one PR. |
| WS | `/ws/{pr_id}` | Streams reviews for the latest job, then `{"done": true}`. May send `{"status": "waiting_quota", "resume_at": ...}`. |

## Tests

```
docker compose exec backend pip install -r requirements-dev.txt
docker compose exec backend python -m pytest -q
```

The current tests cover file filtering, batching, the streaming JSON parser, result normalization and the GitHub client. They use no network and no Gemini requests.

## Known limitations

- Findings carry a code snippet, not a line number, so reviews cannot yet be posted as inline GitHub comments.
- Reviews run only from the web UI; there is no webhook or GitHub App integration.
- The free Gemini tier allows only a few PR reviews per day.
- Review quality is judged by hand; there is no automated evaluation set yet.
- `/history` returns every stored run, including repeated reviews of the same PR.
- Streamed model output is not schema-enforced, so an occasional file falls back to a "could not parse" result.

## Roadmap

1. Integer line numbers validated against the diff, then posting a review back to the PR.
2. An evaluation set of PRs with known bugs, to measure precision and recall per prompt version.
3. Markdown export of a review.
4. Static-analysis pre-pass (linters, secret scanning) fed into the prompt.