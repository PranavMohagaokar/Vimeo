# Filing Desk · Vimeo financial due diligence

**[Open the Vimeo finance brief on Render](https://vimeo-filing-desk.onrender.com/)**. The default brief (`data/saved-brief.json`) is a **hand-reviewed saved example (not agent output)** built on the same deterministic calculator and citation verifier used by live runs. Click the **+$5.636M** operating income improvement to see its calculation, both years’ inputs, and the original filing.

For offline review, download and open [the standalone reviewer brief](Vimeo-finance-brief.html). It contains the same hand-reviewed saved example and evidence. Following a link to the SEC requires an internet connection.

Vimeo's FY2024 operating income rose **$5.636M** on a **$0.208M revenue decline**. Reported sales and marketing expense fell $31.618M. G&A expense rose $27.410M. The operating bridge separates stock-based compensation (SBC) from the four expenses that include it. Click any amount for its signed inputs, formula and filing location. [Vimeo FY2024 Form 10-K, statement of operations](https://www.sec.gov/Archives/edgar/data/1837686/000183768625000024/vmeo-20241231.htm#f-128)

## Two-minute reviewer route

1. **0:00–0:25.** Read the answer at the top. Click **+$5.636M** to see $18.683M less $13.047M. Follow the FY2024 input to the filing.
2. **0:25–1:00.** Open **Sales & marketing** in the operating bridge. Removing its SBC allocation gives a +$27.941M contribution. Scroll to total SBC for the −$20.663M offset. Click a source arrow by the answer to read management's explanation.
3. **1:00–1:35.** In **Cash flow**, compare +$19.076M growth in operating cash flow with the −$5.338M FY2024 deferred revenue cash-flow contribution. Inspect the separate −$7.391M movement in total deferred revenue.
4. **1:35–2:00.** Read the management questions. In a provider-enabled service, select **Ask a question**, choose the filing and submit your own question. For example, ask for the change in operating margin in percentage points.

The [learning guide](docs/learning-guide.md) walks through the actual code, the hand calculations, the evidence limits, four interview questions and a spoken rehearsal.

## Run locally

Use Python 3.12 or newer, Node 22.12 or newer and PostgreSQL. From the project root:

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
npm ci --prefix frontend
npm run build --prefix frontend
```

For the saved example alone, start `uvicorn diligence.api:app --port 8000` and open [the local service](http://127.0.0.1:8000). Live submissions require the database and provider configuration below. The standalone file needs only a browser.

With an existing PostgreSQL database, set `DATABASE_URL` to its connection string. Alternatively, this creates a dedicated development database using Docker:

```sh
docker run --name vimeo-fdd-db -d -p 127.0.0.1:55432:5432 \
  -e POSTGRES_DB=vimeo -e POSTGRES_USER=vimeo -e POSTGRES_PASSWORD=local-development postgres:17
export DATABASE_URL='postgresql://vimeo:local-development@127.0.0.1:55432/vimeo'
```

After the database accepts connections:

```sh
python -m diligence.ingest --check-only
python -m diligence.ingest
# Supply OPENAI_API_KEY in this shell or your server's secret environment for live questions.
uvicorn diligence.api:app --host 127.0.0.1 --port 8000 --workers 1
```

| Variable | Purpose |
|---|---|
| `DATABASE_URL` | PostgreSQL DSN for ingestion, approved evidence, queued runs and verified reports |
| `OPENAI_API_KEY` | Server-side live provider credential. With no key, the saved example remains available |
| `SEC_USER_AGENT` | Descriptive project name and genuine contact email, used only by `--fetch` |
| `TEST_DATABASE_URL` | Test connection with permission to create schemas. Each integration test creates and removes its own random schema |
| `RUN_BROWSER`, `BROWSER_EXECUTABLE` | Set the first to `1` for browser tests. The optional second value points to an installed Chromium-compatible browser |
| `LIVE_SMOKE` | Set to `1` to opt into the provider smoke test with credentials and a test database |
| `PORT` | Supplied by Render to the web process |

## Source and reproducibility

The repository includes the downloaded inline-XBRL filing at [data/vmeo-20241231.htm](data/vmeo-20241231.htm). Accession `0001837686-25-000024`, SHA-256 `d579459fd7893349c345d3f79eba92af752b61b100b52087c5844d123ce87c82`. The importer supports one reviewed filing and the FY2023/FY2024 observations. It uses a reviewed index of original filing element IDs, reads the values from the filing, and resolves their XBRL contexts. Benchmark answers never enter the computation.

For a new download, set `SEC_USER_AGENT` to your project identifier and actual email, then run `python -m diligence.ingest --fetch`. The downloader waits before its single request, checks the exact file hash and replaces the local bytes atomically. Ordinary ingestion uses the bundled file without network access. The deployment uses this offline path.

The parser keeps the source currency, XBRL sign, scale, decimal precision, printed cell, dates, statement, dimension, concept and anchor. Capex illustrates why XBRL sign and printed sign both matter. The payments tag stores a positive spending magnitude, while the statement prints a cash outflow in parentheses. Free cash flow subtracts the spending magnitude once.

`tie_out` checks income against the starting cash-flow line, ending cash against the balance sheet plus restricted cash, and SBC, expense and revenue subtotals before approving the snapshot. A failure raises before publication. Successful facts and excerpts commit together, keyed by snapshot and observation ID. Re-ingestion is idempotent. The saved JSON and shareable HTML can be regenerated:

```sh
python -m diligence.example
npm run build --prefix frontend
python -m diligence.export
```

The [reviewed Karpathy skill](.agents/skills/karpathy-guidelines/SKILL.md) retains its original attribution and MIT declaration. Its [upstream record](.agents/skills/karpathy-guidelines/UPSTREAM.md) pins commit `2c606141936f1eeef17fa3043a72095b4765b9c2`. The [benchmark](vimeo-financial-agent-benchmark.json) reproduces the one supplied in the application brief.

## Live workflow

One FastAPI process serves the built React app and API. One background thread polls PostgreSQL. The four application tables are defined in [schema.sql](diligence/schema.sql).

| Table | Contents |
|---|---|
| `facts` | Approved numeric observations, financial statement, period, normalized unit, XBRL provenance and source IDs |
| `excerpts` | Filing text with accession, hash, section, location and URL |
| `runs` | Owner digest, question, snapshot, timestamps, status, lease, attempt count and tool transcript |
| `reports` | One verified report per run, with claims, quotes, bound calculation inputs and model/prompt versions |

`GET /filings` returns the validated selection and live availability. `POST /analyses` accepts `{"snapshot":"<filing hash>","question":"..."}`, returns HTTP 202 and an ID, and sets an HttpOnly same-site ownership cookie. Poll `GET /analyses/{id}` with the same cookie. Terminal states are `succeeded`, `insufficient_evidence` and `failed`. `GET /example` returns the separately labeled saved report.

An atomic claim uses `FOR UPDATE SKIP LOCKED`. A 100-second lease recovers interrupted work, with one retry. A fenced attempt number and unique report key prevent stale workers from publishing. The transcript records tool requests and results as they happen. New runs are limited to eight per reviewer or client address and forty globally per ten minutes.

The [provider adapter](diligence/provider.py) sends requests to OpenAI using the pinned `gpt-4.1-mini-2025-04-14` snapshot. It exposes exactly three read-only tools. The model chooses approved facts, searches allowlisted filing sections and requests Decimal formulas on fact IDs. The backend caps a run at 18 tool calls, ten provider turns, 80 seconds of agent execution, 2,200 output tokens per turn and a conservative cumulative budget of 96,000 tokens. Queue waiting time is separate. The [verifier](diligence/evidence.py) validates placeholders and requires each answer or driver claim to cite exact text retrieved in this run. Questions have their own field. The model cannot publish, supply executable arithmetic or produce HTML for the UI.

## Verification

```sh
python -m pytest -q
export TEST_DATABASE_URL="$DATABASE_URL"
python -m playwright install chromium
RUN_BROWSER=1 python -m pytest -q
```

The first command runs all unit, calculation and guardrail tests available in the current environment (`tests/test_benchmark.py` runs deterministic calculation and guardrail tests—hard-coded fact IDs, saved-brief checks, and the regex out-of-period check—without calling an LLM). The full command exercises the calculation and guardrail tests, finance checks, invalid evidence, failed publication, run ownership, rate limits, job recovery, report idempotency, actual PostgreSQL, browser submission/polling, citation drawers and the offline HTML. Automated provider tests use `ScriptedProvider`, which is confined to the test suite. For an installed browser, supply its executable via `BROWSER_EXECUTABLE`.

To run the real agent and OpenAI provider against all questions in `vimeo-financial-agent-benchmark.json` (requires `OPENAI_API_KEY` and `DATABASE_URL` with ingested data, and writes `docs/live-eval-results.json`):

```sh
python -m scripts.live_eval
```

The separate live smoke makes a billable provider request when enabled:

```sh
LIVE_SMOKE=1 python -m pytest -q tests/test_workflow.py::test_live_provider
```

It requires a funded `OPENAI_API_KEY` and `TEST_DATABASE_URL`. The human-reviewed saved answer and automated scripted run have different provenance from a live-model result. The filing supports the historical comparison. It does not disclose a full reconciliation of the two deferred revenue measures or establish the sustainability of the savings.

## Render deployment

[render.yaml](render.yaml) specifies one web service and one managed PostgreSQL database in Frankfurt. The blueprint requests free plans. Database connections stay on Render's private network. Build installs Python dependencies and compiles React. Startup rechecks and ingests the pinned snapshot before serving with one worker process. Set `OPENAI_API_KEY` as a server environment secret for live questions.

The public app serves the saved reviewer brief. [Render Blueprint specification](https://render.com/docs/blueprint-spec)
