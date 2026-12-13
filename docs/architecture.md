# Architecture and operations guide

This document holds the detailed setup, ingestion, verification, and deployment reference moved from the top-level README.

## Two-minute reviewer route

1. **0:00–0:25.** Read the answer at the top of the brief. Click **+$5.636M** to see $18.683M less $13.047M, and follow the FY2024 input link to the SEC filing.
2. **0:25–1:00.** Open **Sales & marketing** in the operating bridge. Removing its SBC allocation gives a +$27.941M contribution. Scroll to total SBC for the −$20.663M offset. Click a source arrow by the answer to read management's explanation.
3. **1:00–1:35.** In **Cash flow**, compare +$19.076M growth in operating cash flow with the −$5.338M FY2024 deferred revenue cash-flow contribution. Inspect the separate −$7.391M movement in total deferred revenue.
4. **1:35–2:00.** Read the management questions. In a provider-enabled service (`live: true`), select **Ask a question**, choose the filing, and submit your own question (for example, the change in operating margin in percentage points).

## Local PostgreSQL and live setup

With an existing PostgreSQL database, set `DATABASE_URL` to its connection string. To spin up a local development database with Docker:

```sh
docker run --name vimeo-fdd-db -d -p 127.0.0.1:55432:5432 \
  -e POSTGRES_DB=vimeo -e POSTGRES_USER=vimeo -e POSTGRES_PASSWORD=local-development postgres:17
export DATABASE_URL='postgresql://vimeo:local-development@127.0.0.1:55432/vimeo'
```

After PostgreSQL accepts connections:

```sh
python -m diligence.ingest --check-only
python -m diligence.ingest
# Supply OPENAI_API_KEY in this shell or your server's secret environment for live questions.
uvicorn diligence.api:app --host 127.0.0.1 --port 8000 --workers 1
```

| Variable | Purpose |
|---|---|
| `DATABASE_URL` | PostgreSQL DSN for ingestion, approved evidence, queued runs, and verified reports |
| `OPENAI_API_KEY` / `GROQ_API_KEY` / `XAI_API_KEY` | Server-side live provider credential (`openai`, `groq`, or `xai`). With no key, the saved brief remains available |
| `LLM_PROVIDER`, `LLM_MODEL` | Optional overrides (`openai`, `groq`, or `xai`; defaults: `gpt-4.1-mini-2025-04-14`, `openai/gpt-oss-120b`, `grok-3-mini`) |
| `SEC_USER_AGENT` | Descriptive project name and genuine contact email, used only by `--fetch` |
| `TEST_DATABASE_URL` | Test connection with permission to create schemas. Each integration test creates and drops its own random schema |
| `TRUST_PROXY` | Set to `1` when behind a reverse proxy (outside Render, where `RENDER` is set automatically) to read `True-Client-IP` / `X-Forwarded-For` |
| `RUN_BROWSER`, `BROWSER_EXECUTABLE` | Set `RUN_BROWSER=1` for Playwright browser tests; optionally point `BROWSER_EXECUTABLE` to Chromium |
| `LIVE_SMOKE` | Set to `1` to opt into the billable `test_live_provider` smoke test |
| `PORT` | Supplied by Render to the web process |

## Source and reproducibility

The repository includes the downloaded inline-XBRL filing at [data/vmeo-20241231.htm](../data/vmeo-20241231.htm) (accession `0001837686-25-000024`, SHA-256 `d579459fd7893349c345d3f79eba92af752b61b100b52087c5844d123ce87c82`). The importer validates this exact hash, parses a reviewed index of original filing element IDs, and resolves their FY2023/FY2024 XBRL contexts.

For a fresh SEC download, set `SEC_USER_AGENT` to a project identifier and genuine email, then run `python -m diligence.ingest --fetch`. Ordinary ingestion and deployment use the bundled file without network access.

The parser records source currency, XBRL sign, scale, decimal precision, printed cell text, period dates, statement, dimension, concept, and anchor. Capex illustrates why both XBRL sign and printed sign matter: the XBRL payments tag stores a positive spending magnitude while the cash-flow table prints a cash outflow in parentheses, so free cash flow subtracts the spending magnitude once.

`tie_out` verifies net income against the starting cash-flow line, ending cash against cash plus restricted cash, and SBC, expense, and revenue subtotals before publishing facts and excerpts atomically. Re-ingestion is idempotent. To regenerate the saved brief JSON and offline HTML:

```sh
python -m diligence.example
npm run build --prefix frontend
python -m diligence.export
```

## Live workflow and schema

One FastAPI process serves the built React app and API, and one background thread polls PostgreSQL. The four application tables are defined in [schema.sql](../diligence/schema.sql):

| Table | Contents |
|---|---|
| `facts` | Approved numeric observations, financial statement, period, normalized unit, XBRL provenance, and source IDs |
| `excerpts` | Filing text with accession, hash, section, location, and URL |
| `runs` | Owner digest, client address digest, question, snapshot, timestamps, status, lease, attempt count, and tool transcript |
| `reports` | One verified report per run, with claims, quotes, bound calculation inputs, and model/prompt versions |

- `GET /healthz` returns `{"status": "ok"}` with no database dependency.
- `GET /filings` returns the validated filing metadata and `live` availability (`live: false` when `DATABASE_URL` is unset, unreachable, or unpublished, or when `OPENAI_API_KEY` is absent).
- `GET /example` returns `data/saved-brief.json`.
- `POST /analyses` accepts `{"snapshot":"<filing hash>","question":"..."}`, returns HTTP 202 and an ID, and sets an `HttpOnly`, `SameSite=Strict` ownership cookie.
- `GET /analyses/{id}` polls run status (`queued`, `running`, `succeeded`, `insufficient_evidence`, or `failed`) with the same cookie.

Worker claims use `FOR UPDATE SKIP LOCKED` with a 100-second lease, one retry, and a fenced attempt number. New runs are rate-limited to 8 per reviewer cookie or client IP and 40 globally per 10 minutes. Behind Render's proxy (`--proxy-headers --forwarded-allow-ips='*'`), `client_ip` resolves `True-Client-IP` or the rightmost non-internal `X-Forwarded-For` address so visitors do not share one proxy IP bucket.

The [provider adapter](../diligence/provider.py) sends OpenAI-compatible chat-completion requests (OpenAI `gpt-4.1-mini-2025-04-14`, Groq `openai/gpt-oss-120b`, or xAI `grok-3-mini`) with three read-only tools (`get_financial_facts`, `search_filing`, `calculate_metric`). Runs are capped at 18 tool calls, 10 turns, 120 seconds, 2,200 output tokens per turn, and a 96,000-token budget. The [verifier](../diligence/evidence.py) rejects any unverified numeric prose or misquoted excerpt before publication.

## Verification and live evaluation

```sh
python -m pytest -q
export TEST_DATABASE_URL="$DATABASE_URL"
python -m playwright install chromium
RUN_BROWSER=1 python -m pytest -q
```

- `tests/test_benchmark.py` runs **deterministic calculation and guardrail tests** (hard-coded fact IDs, saved-brief consistency, and the regex out-of-period check before any model call) plus unit tests for `scripts/live_eval.py`. It does not call an LLM.
- Automated workflow tests use `ScriptedProvider`, which is confined to the test suite.
- To run all questions in `vimeo-financial-agent-benchmark.json` through the real agent and OpenAI provider (requires `OPENAI_API_KEY` and `DATABASE_URL` with ingested data, writes `docs/live-eval-results.json`):

```sh
python -m scripts.live_eval
```

- To run the single-question live smoke test against `TEST_DATABASE_URL`:

```sh
LIVE_SMOKE=1 python -m pytest -q tests/test_workflow.py::test_live_provider
```

## Render deployment

[render.yaml](../render.yaml) defines one web service and one managed PostgreSQL database in Frankfurt. Startup runs `python -m diligence.ingest --non-fatal` and continues into `uvicorn` even if the database is unreachable or expired; `healthCheckPath` points to `/healthz`, so the saved brief remains online without a live database.
