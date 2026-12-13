# Filing Desk · Vimeo financial due diligence

Evidence-grounded financial diligence brief and filing-question verifier built on Vimeo's FY2024 Form 10-K.

## Live & offline brief

- **Live deployment:** **[Open Filing Desk on Render](https://vimeo-filing-desk.onrender.com/)**
- **Offline review:** Download and open [Vimeo-finance-brief.html](Vimeo-finance-brief.html) in a browser (SEC source links require internet).

> **Note:** The default brief (`data/saved-brief.json`) is a **hand-reviewed saved example (not agent output)** built on the same deterministic calculator and citation verifier used by live runs.

## Key finding

Vimeo's FY2024 GAAP operating income rose **+$5.636M** ($13.047M to $18.683M) despite a **−$0.208M** revenue decline ($417.214M to $417.006M). Reported sales & marketing fell **$31.618M**, while G&A rose **$27.410M** and total stock-based compensation (SBC) rose **$20.663M**. Removing SBC allocations shows ex-SBC S&M contributed **+$27.941M** and ex-SBC G&A was **−$0.778M**, while adding back total SBC raises operating income from $25.089M (FY2023) to $51.388M (FY2024). See the [one-page finance memo](docs/one-page-memo.md) and the [Vimeo FY2024 Form 10-K](https://www.sec.gov/Archives/edgar/data/1837686/000183768625000024/vmeo-20241231.htm#f-128).

## Screenshot

> **Screenshot placeholder:** Add a screenshot of the live Render brief UI (`docs/screenshot.png`) before final submission.

## How it works

1. **Deterministic ingestion & tie-out ([source.py](diligence/source.py), [finance.py](diligence/finance.py)):** Parses the bundled inline-XBRL filing (`data/vmeo-20241231.htm`) and reconciles net income, cash, SBC allocations, expenses, and revenue subtotals before publication.
2. **Constrained agent & verifier ([agent.py](diligence/agent.py), [evidence.py](diligence/evidence.py)):** Exposes three read-only tools (`get_financial_facts`, `search_filing`, `calculate_metric`). Every number in prose must reference a server-computed `{{calc:ID}}` and every claim must cite an exact retrieved excerpt; out-of-period questions are rejected before calling the model.
3. **Resilient API & React UI ([api.py](diligence/api.py), [frontend](frontend/src/main.jsx)):** Serves the saved brief and `/example` even when PostgreSQL is unset or unreachable (`/filings` reports `live: false`, `/healthz` needs no DB). When `DATABASE_URL` and a provider API key (`OPENAI_API_KEY`, `GROQ_API_KEY`, or `XAI_API_KEY`) are configured, a background worker runs queued live questions with proxy-aware per-client rate limiting.

Deep technical detail, schema, environment variables, and the two-minute reviewer route are in [docs/architecture.md](docs/architecture.md) and [docs/learning-guide.md](docs/learning-guide.md).

## Run and test

Install Python 3.12+ and Node 22.12+:

```sh
python3.12 -m venv .venv && source .venv/bin/activate
python -m pip install -r requirements-dev.txt
npm ci --prefix frontend && npm run build --prefix frontend
```

Run the saved brief locally (no database or API key required):

```sh
uvicorn diligence.api:app --host 127.0.0.1 --port 8000 --workers 1
```

Run unit, **calculation and guardrail tests** (`tests/test_benchmark.py` checks deterministic formulas, saved-brief consistency, and the regex period guardrail without calling an LLM):

```sh
python -m pytest -q
```

Run the real agent and configured LLM provider against all questions in `vimeo-financial-agent-benchmark.json` (requires `DATABASE_URL` and `OPENAI_API_KEY`, `GROQ_API_KEY`, or `XAI_API_KEY`; writes `docs/live-eval-results.json`):

```sh
python -m scripts.live_eval
```

For full PostgreSQL, browser, and live-smoke test instructions, see [docs/architecture.md](docs/architecture.md).

## Live evaluation & known failures

- **Recorded baseline run ([docs/live-eval-results.json](docs/live-eval-results.json)):** `groq` (`openai/gpt-oss-120b`), pre-fix run **2/8 passed overall** — **1/6** auto-scored model-involving checks (`operating_margin_change`), plus **1/1** `guardrail (no model call)` (`out_of_period` regex). Subsequent agent/provider fixes (tool retries, `free_cash_flow` inputs, formula enum prompting, auto-attached statement excerpts, separate tool/JSON calls for Groq, rounded unit display, 120s timeout) pass all unit tests and await a live re-run via `python -m scripts.live_eval`.
- **Known failures (pre-fix Groq run & environment):** `revenue_2024` skipped `search_filing`; `cash_flow_2024` passed `capex` to `free_cash_flow`; `revenue_growth`, `cash_flow_growth`, and `revenue_bridge` hit Groq `tool_use_failed` during finalization; `business_interpretation` timed out at 80s (`reasoning_effort` was medium); OpenAI (`gpt-4.1-mini-2025-04-14`) returned HTTP 429 quota/billing errors on the local account.
