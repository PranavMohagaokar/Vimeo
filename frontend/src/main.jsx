import React, { useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import "@fontsource/dm-sans/latin-400.css";
import "@fontsource/dm-sans/latin-500.css";
import "@fontsource/dm-sans/latin-600.css";
import "@fontsource/dm-sans/latin-700.css";
import "@fontsource/instrument-serif/latin-400.css";
import "./style.css";

const money = (row, signed = false, currency = true) => {
  const value = Number(row.value);
  const sign = value < 0 ? "−" : signed && value > 0 ? "+" : "";
  if (row.unit === "USD millions")
    return (
      sign +
      (currency ? "$" : "") +
      Math.abs(value).toFixed(3) +
      (currency ? "M" : "")
    );
  return (
    sign +
    Math.abs(value).toFixed(2) +
    (row.unit === "percent" ? "%" : " percentage points")
  );
};

async function read(url, options) {
  if (window.savedFiling && url in window.savedFiling)
    return window.savedFiling[url];
  const res = await fetch(url, options);
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(
      typeof body.detail === "string"
        ? body.detail
        : "Could not load the analysis.",
    );
  }
  return res.json();
}

function Modal({ children, onClose, drawer = false }) {
  const ref = useRef(null);
  useEffect(() => {
    const modal = ref.current;
    modal.showModal();
    return () => modal.close();
  }, []);
  return (
    <dialog
      ref={ref}
      className={drawer ? "drawer" : "ask-dialog"}
      aria-label={drawer ? "Evidence" : "Ask a question"}
      onCancel={onClose}
      onClick={(e) => {
        if (e.target === ref.current) onClose();
      }}
    >
      <div className="dialog-content">
        <button className="close" onClick={onClose} aria-label="Close dialog">
          ×
        </button>
        {children}
      </div>
    </dialog>
  );
}

function Evidence({ selection, report, close }) {
  const { calculations, evidence } = report;
  const calc = calculations[selection];
  return (
    <Modal drawer onClose={close}>
      <div className="kicker">Filing evidence</div>
      {calc ? (
        <>
          <h2>{calc.label}</h2>
          <strong className="proof-number">{money(calc)}</strong>
          <h3>Formula</h3>
          <code>{calc.formula}</code>
          <h3>Calculation inputs</h3>
          {calc.inputs.map((id) => {
            const f = evidence.facts[id];
            return (
              <article className="input-fact" key={id}>
                <div className="fact-head">
                  <b>
                    {f.metric.startsWith("sbc_") ? "SBC allocation · " : ""}
                    {f.label}
                  </b>
                  <span>{money(f)}</span>
                </div>
                <div className="muted">
                  {f.section} · FY{f.year}
                </div>
                <p>As filed {f.displayed} · USD thousands</p>
                <code>
                  {f.id} · {f.concept}
                </code>
                <a target="_blank" rel="noreferrer" href={f.url}>
                  Open filing at {f.anchor} ↗
                </a>
              </article>
            );
          })}
        </>
      ) : (
        <>
          <h2>Source evidence</h2>
          {selection.map((ref) => {
            const src = evidence.excerpts[ref.excerpt_id];
            return (
              <article className="input-fact" key={ref.excerpt_id}>
                <div className="kicker">{src.section}</div>
                <blockquote>{ref.quote}</blockquote>
                <div className="muted">{src.location}</div>
                <a target="_blank" rel="noreferrer" href={src.url}>
                  Open filing passage ↗
                </a>
              </article>
            );
          })}
        </>
      )}
      <div className="hash">
        <b>Filing snapshot · SHA-256</b>
        <code>{report.snapshot}</code>
      </div>
    </Modal>
  );
}

function Figure({ row, inspect, signed = false, currency = true }) {
  return (
    <button
      className="figure"
      onClick={() => inspect(row.id)}
      title={"Inspect " + row.label}
    >
      {money(row, signed, currency)}
    </button>
  );
}

const TRAILING_UNIT =
  /^(?:\s*%|\s+(?:USD\s+millions?|million\s+dollars?|percentage\s+points?|percent|pp)\b)/i;

function ReferencedText({ text, report, inspect }) {
  const parts = text.split(/(\{\{calc:c[0-9a-f]{16}\}\})/);
  return parts.map((part, i) => {
    if (part.startsWith("{{calc:")) {
      return (
        <Figure
          key={i}
          row={report.calculations[part.slice(7, -2)]}
          inspect={inspect}
        />
      );
    }
    const clean =
      i > 0 && parts[i - 1].startsWith("{{calc:")
        ? part.replace(TRAILING_UNIT, "")
        : part;
    return clean;
  });
}

function Claim({ claim, report, inspect }) {
  return (
    <>
      <ReferencedText text={claim.text} report={report} inspect={inspect} />{" "}
      <button
        className="source-key"
        aria-label="View claim sources"
        onClick={() => inspect(claim.evidence)}
      >
        ↗
      </button>
    </>
  );
}

const bridgeItems = [
  ["oi.2023", "Opening operating income"],
  ["bridge.revenue", "Revenue"],
  ["bridge.cost", "Cost of revenue"],
  ["bridge.rd", "Research & development"],
  ["bridge.marketing", "Sales & marketing"],
  ["bridge.ga", "General & administrative"],
  ["bridge.depreciation", "Depreciation"],
  ["bridge.amortization", "Amortization"],
  ["bridge.sbc", "Stock-based compensation"],
  ["oi.2024", "Closing operating income"],
];

function Bridge({ exhibit, inspect }) {
  let running = 0;
  const bars = bridgeItems.map(([key, label]) => {
    const row = exhibit(key);
    const value = Number(row.value);
    const endpoint = key.startsWith("oi.");
    const start = endpoint ? 0 : running;
    running = start + value;
    return { row, label, endpoint, value, start, end: running };
  });
  const max = Math.max(...bars.map((b) => b.end)) * 1.05;
  return (
    <section id="bridge" className="section">
      <div className="kicker">Operating performance</div>
      <div className="section-title">
        <h2>Operating income bridge</h2>
        <span className="units">USD millions</span>
      </div>
      <p className="intro">
        Cost of revenue, R&D, marketing and G&A exclude stock-based compensation
        (SBC). Select a line to inspect its calculation.
      </p>
      <div className="chart" aria-label="Operating income waterfall">
        <div className="chart-head">
          <span>Income driver</span>
          <span className="legend">
            <i /> Increase <i /> Decrease
          </span>
          <span>Amount</span>
        </div>
        {bars.map(({ row, label, endpoint, value, start, end }) => (
          <button
            key={row.key}
            className={"chart-row " + (endpoint ? "endpoint" : "")}
            onClick={() => inspect(row.id)}
          >
            <span>{label}</span>
            <span className="track">
              <i
                className={endpoint ? "base" : value > 0 ? "gain" : "loss"}
                style={{
                  left: (Math.min(start, end) / max) * 100 + "%",
                  width: Math.max(0.7, (Math.abs(value) / max) * 100) + "%",
                }}
              />
            </span>
            <span className="chart-value">{money(row, !endpoint, false)}</span>
          </button>
        ))}
      </div>
      <div className="adjust">
        <div>
          <h3>Operating income plus SBC</h3>
          <p>
            This illustration adds back only stock-based compensation. Vimeo’s
            adjusted EBITDA makes additional adjustments.
          </p>
        </div>
        {[2023, 2024].map((y) => (
          <div key={y}>
            <small>FY{y}</small>
            <Figure row={exhibit("sbc_only." + y)} inspect={inspect} />
          </div>
        ))}
      </div>
    </section>
  );
}

function CashFlow({ exhibit, inspect }) {
  const items = [
    ["revenue", "Revenue"],
    ["ocf", "Operating cash flow"],
    ["cf_sbc", "Noncash SBC add-back"],
    ["deferred_current", "Current deferred revenue"],
    ["deferred_noncurrent", "Non-current deferred revenue"],
    ["deferred", "Total deferred revenue balance"],
    ["cf_deferred", "Deferred revenue in operating cash flow"],
  ];
  return (
    <section id="cash" className="section">
      <div className="kicker">Cash conversion</div>
      <div className="section-title">
        <h2>Revenue & cash flow</h2>
        <span className="units">USD millions</span>
      </div>
      <p className="intro">
        Compare the year-end deferred revenue balance with the separately
        reported cash-flow contribution.
      </p>
      <div className="table-scroll">
        <table>
          <thead>
            <tr>
              <th>Measure</th>
              <th>FY2023</th>
              <th>FY2024</th>
              <th>Change</th>
            </tr>
          </thead>
          <tbody>
            {items.map(([k, label]) => (
              <tr key={k}>
                <th>{label}</th>
                {[k + ".2023", k + ".2024", "change." + k].map((id, i) => (
                  <td key={id}>
                    <Figure
                      row={exhibit(id)}
                      inspect={inspect}
                      signed={i === 2}
                      currency={false}
                    />
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function App() {
  const [meta, setMeta] = useState(null),
    [report, setReport] = useState(null),
    [saved, setSaved] = useState(true);
  const [question, setQuestion] = useState(""),
    [asked, setAsked] = useState(""),
    [filing, setFiling] = useState("");
  const [ask, setAsk] = useState(false),
    [selection, setSelection] = useState(null),
    [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  const reportTop = useRef(null);
  useEffect(() => {
    Promise.all([read("/filings"), read("/example")])
      .then(([m, r]) => {
        setMeta(m);
        setReport(r);
        setFiling(m.filings[0].hash);
        setQuestion(m.example_question);
        setAsked(m.example_question);
      })
      .catch((e) => setError(e.message));
  }, []);
  async function submit(event) {
    event.preventDefault();
    setBusy(true);
    setError("");
    setStatus("Submitting question…");
    setAsk(false);
    try {
      const job = await read("/analyses", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question, snapshot: filing }),
      });
      for (;;) {
        const run = await read("/analyses/" + job.id);
        if (run.status === "succeeded") {
          setReport(run.report);
          setSaved(false);
          setAsked(run.question);
          setStatus("");
          reportTop.current?.scrollIntoView();
          break;
        }
        if (["failed", "insufficient_evidence"].includes(run.status)) {
          setStatus(run.error);
          break;
        }
        setStatus(
          run.status === "queued"
            ? "Question queued…"
            : "Reading filing evidence and checking calculations…",
        );
        await new Promise((resolve) => setTimeout(resolve, 750));
      }
    } catch (e) {
      setStatus("");
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }
  async function showExample() {
    try {
      setReport(await read("/example"));
      setSaved(true);
      setAsked(meta.example_question);
      setStatus("");
      setError("");
      setAsk(false);
    } catch (e) {
      setError(e.message);
    }
  }
  if (!report || !meta)
    return (
      <main className="loading">{error || "Opening the filing brief…"}</main>
    );
  const exhibit = (key) => report.calculations[report.brief.exhibits[key]];
  const claim = (c, i) => (
    <Claim key={i} claim={c} report={report} inspect={setSelection} />
  );
  return (
    <>
      <header className="mast">
        <div className="mast-inner">
          <div className="brand">
            <i className="mark">
              <b />
              <b />
              <b />
            </i>
            Filing Desk
          </div>
          <span className="mast-desc">Financial due diligence</span>
          <button className="ask" onClick={() => setAsk(true)} disabled={busy}>
            Ask a question <span>↗</span>
          </button>
        </div>
      </header>
      <main>
        <div className="title-line">
          <div>
            <div className="kicker">Financial diligence brief</div>
            <h1>Vimeo, Inc.</h1>
          </div>
          <a
            className="filing-link"
            href={meta.filings[0].url}
            target="_blank"
            rel="noreferrer"
          >
            View Form 10-K <span>↗</span>
          </a>
        </div>
        <div className="meta">
          <span className="period">
            FY2024 <i /> FY2023
          </span>
          <span>
            Fiscal year ended{" "}
            {new Intl.DateTimeFormat("en-US", {
              dateStyle: "long",
              timeZone: "UTC",
            }).format(new Date(meta.filings[0].period_end))}
          </span>
        </div>
        {!status && !error && (
          <nav>
            <a href="#answer">Brief</a>
            <a href="#bridge">Operating bridge</a>
            <a href="#cash">Cash flow</a>
            <a href="#management">Management questions</a>
          </nav>
        )}
        {!!(status || error) && (
          <div role="status" className="status">
            {status || error}
            {!busy && <button onClick={showExample}>Open saved example</button>}
          </div>
        )}
        {!status && !error && (
          <>
            <div id="answer" className="hero" ref={reportTop}>
              <article className="answer">
                <div className="kicker">
                  <i className="dot" />{" "}
                  {saved
                    ? "Hand-reviewed saved example (not agent output)"
                    : "Live analysis"}
                </div>
                <div className="asked">{asked}</div>
                <h2>{claim(report.brief.answer[0])}</h2>
                {report.brief.answer.slice(1).map((c, i) => (
                  <p key={i}>{claim(c)}</p>
                ))}
              </article>
              <aside className="score">
                <div className="kicker">GAAP operating income</div>
                <div className="big">
                  <Figure
                    row={exhibit("bridge.change")}
                    inspect={setSelection}
                    signed
                  />
                </div>
                <div className="score-note">Year-over-year improvement</div>
                <div className="score-foot">
                  {[2023, 2024].map((y) => (
                    <div key={y}>
                      <small>FY{y}</small>
                      <Figure row={exhibit("oi." + y)} inspect={setSelection} />
                    </div>
                  ))}
                </div>
              </aside>
            </div>
            {!!report.brief.drivers.length && (
              <section className="drivers">
                <h3>What drove the change</h3>
                <ul>
                  {report.brief.drivers.map((c, i) => (
                    <li key={i}>{claim(c)}</li>
                  ))}
                </ul>
              </section>
            )}
            <Bridge exhibit={exhibit} inspect={setSelection} />
            <CashFlow exhibit={exhibit} inspect={setSelection} />
            <section id="management" className="section">
              <div className="kicker">Follow-up diligence</div>
              <h2>Questions for management</h2>
              <ul className="questions">
                {report.brief.questions_for_management.map((q) => (
                  <li key={q}>
                    <ReferencedText
                      text={q}
                      report={report}
                      inspect={setSelection}
                    />
                  </li>
                ))}
              </ul>
            </section>
          </>
        )}
        <footer>
          <span>Filing Desk · Vimeo, Inc.</span>
          <a href={meta.filings[0].url} target="_blank" rel="noreferrer">
            SEC accession {meta.filings[0].accession} ↗
          </a>
        </footer>
      </main>
      {selection && (
        <Evidence
          selection={selection}
          report={report}
          close={() => setSelection(null)}
        />
      )}
      {ask && (
        <Modal onClose={() => setAsk(false)}>
          <div className="kicker">Filing analyst</div>
          <h2>Ask a question</h2>
          <form onSubmit={submit}>
            <label>
              Source filing
              <select
                value={filing}
                onChange={(e) => setFiling(e.target.value)}
              >
                {meta.filings.map((f) => (
                  <option key={f.hash} value={f.hash}>
                    {f.label}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Reviewer question
              <textarea
                required
                minLength={4}
                maxLength={600}
                value={question}
                onChange={(e) => setQuestion(e.target.value)}
              />
            </label>
            {!meta.live && (
              <p className="muted">
                Live provider unavailable. The hand-reviewed saved example (not
                agent output) is ready to explore.
              </p>
            )}
            <div className="actions">
              <button type="button" onClick={showExample}>
                Open saved example
              </button>
              <button
                type="submit"
                className="primary"
                disabled={!meta.live || busy}
              >
                Run analysis ↗
              </button>
            </div>
          </form>
        </Modal>
      )}
    </>
  );
}

createRoot(document.getElementById("root")).render(<App />);
