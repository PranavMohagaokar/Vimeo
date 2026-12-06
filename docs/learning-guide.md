# Defending the Vimeo brief

All dollar examples below are USD millions. FY2023 and FY2024 are years ended December 31. The source is the [FY2024 Form 10-K](https://www.sec.gov/Archives/edgar/data/1837686/000183768625000024/vmeo-20241231.htm). The brief evaluates the historical comparison using information available in that filing.

## 1. Ingestion and tie-outs

**Business question.** Can we trust the starting figures enough to explain a change in performance? A tie-out compares two observations that accounting says must agree.

**Finance.** The income statement measures earnings over a period. The indirect cash flow statement starts with those earnings, reverses noncash items and adjusts for timing differences between earning, billing and paying. The balance sheet records assets and obligations at a date. Its cash line excludes restricted cash held in other current assets. The ending cash-flow line explicitly includes that restricted amount. Restricted means the company faces limits on how it can use the money. Matching these totals checks classification and extraction. It gives no assurance about the profitability of an individual customer.

**Code.** In `diligence/source.py`, `parse_filing` checks the downloaded bytes against the reviewed SHA-256, reads each inline-XBRL observation and resolves its context and currency. XBRL is a tag identifying a financial concept, its period and measurement unit. For example, f-980 contains 217, in USD, scale 3. Multiplying by 1,000 gives $217,000. The app stores 0.217 million alongside the raw value, sign, scale, dates, statement, dimension and link. The XBRL IDs f-170 and f-285 both describe net income with the same period but occur on different statements. Keeping both lets a mistaken read fail. `diligence/finance.py::tie_out` raises on any difference. `diligence/db.py::publish` checks before inserting either facts or excerpts and commits them together.

| Check | FY2023 | FY2024 |
|---|---:|---:|
| Net earnings, income statement / cash-flow starting line | 22.032 / 22.032 | 27.012 / 27.012 |
| Balance-sheet cash + restricted = cash-flow ending cash | 301.372 + 0.064 = 301.436 | 325.276 + 0.217 = 325.493 |
| Function residual for each check | 0.000 | 0.000 |

**Verification.** Read the two net earnings rows, then go to Note 16 for restricted cash. The four residuals from `python -m diligence.ingest --check-only` match the hand calculation. `tests/test_finance.py::test_failed_tie_out_prevents_publication` changes the cash or earnings observation and checks that publication stops. [Balance sheet](https://www.sec.gov/Archives/edgar/data/1837686/000183768625000024/vmeo-20241231.htm#f-54) · [Cash flows](https://www.sec.gov/Archives/edgar/data/1837686/000183768625000024/vmeo-20241231.htm#f-285) · [Note 16](https://www.sec.gov/Archives/edgar/data/1837686/000183768625000024/vmeo-20241231.htm#f-980)

**Interview question.** Why add restricted cash? **Model answer.** The cash flow statement includes it in ending cash. Note 16 locates it in other current assets, so I add it once to balance-sheet cash to compare like with like.

## 2. Operating income and stock-based compensation

**Business question.** Did the business earn more because it sold more, spent less, or changed how it compensated employees?

**Finance.** GAAP means generally accepted accounting principles. Operating income is revenue less the costs of providing services and running the business, before interest and taxes. An expense decrease raises profit. Stock-based compensation (SBC) records employee or board compensation linked to equity awards. It sits inside four reported expense lines. To show SBC separately, subtract the signed allocation from each line in each year first.

**Code and worked example.** In `diligence/finance.py::calculate`, the `operating_bridge` branch uses old expense minus new expense after removing SBC. Sales and marketing went from 151.487 to 119.869, a 31.618 saving. Its expense excluding SBC went from 151.487 − 9.661 = 141.826 to 119.869 − 5.984 = 113.885. The resulting 27.941 saving enters the bridge. G&A means general and administrative expense. In FY2023 its SBC allocation was a credit of −14.368. Expense before SBC was 49.194 − (−14.368) = 63.562. FY2024 was 76.604 − 12.264 = 64.340. That gives a −0.778 contribution. Management linked the reported G&A increase primarily to SBC following board and executive turnover in the comparison year. [Income statement and allocations](https://www.sec.gov/Archives/edgar/data/1837686/000183768625000024/vmeo-20241231.htm#f-140) · [Management discussion](https://www.sec.gov/Archives/edgar/data/1837686/000183768625000024/vmeo-20241231.htm#i8cf7dd66ff02453c8ef395e8442b76b2_52)

| Driver | Contribution to operating income |
|---|---:|
| Revenue | −0.208 |
| Cost of revenue excluding SBC | +0.606 |
| Research and development excluding SBC | −4.352 |
| Sales and marketing excluding SBC | +27.941 |
| G&A excluding SBC | −0.778 |
| Depreciation | +1.641 |
| Amortization | +1.449 |
| Total SBC, 12.042 − 32.705 | −20.663 |
| **Sum** | **+5.636** |

Management also describes a roughly 20.9 increase in SBC within operating expenses. Those lines exclude cost of revenue, whose SBC declined by 0.239. Across all four functions the increase is 20.902 − 0.239 = 20.663. This explains the different scopes in the MD&A and the full bridge.

**Verification.** Add the eight contributions to 13.047 to get 18.683. `test_bridge_and_signed_sbc` checks every contribution, the sum, the sign of the credit and both SBC-only figures. Depreciation and amortization spread earlier spending on physical and intangible assets across their useful lives. Adding only SBC back gives 13.047 + 12.042 = 25.089 and 18.683 + 32.705 = 51.388. This illustration isolates the effect of equity compensation on the comparison. Vimeo's adjusted EBITDA also excludes depreciation, amortization, certain contingent consideration adjustments and restructuring costs. It reports 34.417 and 55.339 respectively. [Vimeo's non-GAAP reconciliation](https://www.sec.gov/Archives/edgar/data/1837686/000183768625000024/vmeo-20241231.htm#:~:text=Contingent%20consideration%20fair%20value%20adjustments)

**Interview question.** Would you treat the SBC add-back as sustainable earnings? **Model answer.** It helps isolate how higher noncash compensation affected the year-on-year comparison. Equity awards can dilute shareholders. I would ask about recurring grants, dilution and the cost of retaining the same people.

## 3. Deferred revenue and cash flow

**Business question.** Did stronger cash flow come from collecting more subscription cash in advance, and can it continue?

**Finance.** Revenue recognition records sales as Vimeo delivers its service. An annual customer can pay before Vimeo earns the full subscription fee. Vimeo records a liability for the remaining service obligation. The policy includes amounts received or contractually due in advance. The current portion is expected to be fulfilled within a year. A closing balance is a stock at a date. A cash-flow adjustment measures an effect over a period.

**Code and worked example.** `parse_filing` reads current and non-current balances from the two rows in Note 3, including the deferred portion within other long-term liabilities. `calculate(..., "cash_comparison", ...)` adds them within each year, then subtracts the old total. It reads the separately tagged cash-flow contribution from f-318 and f-319. Independent inputs prevent the tempting substitution of a balance delta for a cash-flow adjustment. [Note 3](https://www.sec.gov/Archives/edgar/data/1837686/000183768625000024/vmeo-20241231.htm#f-464) · [Cash-flow adjustment](https://www.sec.gov/Archives/edgar/data/1837686/000183768625000024/vmeo-20241231.htm#f-318)

| Measure | FY2023 | FY2024 | Change |
|---|---:|---:|---:|
| Revenue | 417.214 | 417.006 | −0.208 |
| Operating cash flow | 37.785 | 56.861 | +19.076 |
| Current deferred revenue | 168.610 | 161.923 | −6.687 |
| Non-current deferred revenue | 1.216 | 0.512 | −0.704 |
| Combined balance | 169.826 | 162.435 | −7.391 |
| Cash-flow contribution of deferred revenue | +4.128 | −5.338 | −9.466 |
| Noncash SBC added back to earnings | 12.042 | 32.705 | +20.663 |

**Verification.** (161.923 + 0.512) − (168.610 + 1.216) = −7.391. The separately reported FY2024 cash-flow contribution is −5.338. The filing does not reconcile the 2.053 difference line by line. Ask for the roll-forward including currency and other noncash effects before attributing the difference. `test_deferred_and_cash_flow` checks these independent outputs. Operating cash flow rose as earnings and noncash adjustments increased, despite cash used by deferred revenue. SBC is added back because it reduced earnings without using operating cash. Management attributes the deferred revenue decline primarily to lower Self-Serve & Add-Ons and Other bookings, partly offset by Enterprise. [Cash flow statement](https://www.sec.gov/Archives/edgar/data/1837686/000183768625000024/vmeo-20241231.htm#f-288) · [Liquidity discussion](https://www.sec.gov/Archives/edgar/data/1837686/000183768625000024/vmeo-20241231.htm#i8cf7dd66ff02453c8ef395e8442b76b2_61)

**Interview question.** What would you ask for before projecting the cash improvement forward? **Model answer.** Show me bookings, renewals, billing terms and collection dates by customer cohort, plus a deferred revenue roll-forward. I want to separate repeatable collections from payment timing and understand how much cash conversion depends on equity compensation.

## 4. Agent and verifier

**Business question.** Can a reviewer challenge an interpretation and reach the original evidence while the discussion is still on that question?

**Finance.** An operating income bridge is an accounting identity. If the lines do not add to the reported change, the bridge is wrong. The statement establishes *what* changed. Management's discussion and analysis (MD&A) provides management's account of *why*. The filing cannot establish how future customers will respond to a smaller advertising budget.

**Trace one question.**

1. In `frontend/src/main.jsx`, `App.submit` sends the reviewer's question and chosen snapshot to `POST /analyses`. `diligence/api.py::create_app` validates them and limits submissions in a PostgreSQL transaction. The browser receives a run ID and a random, HttpOnly ownership cookie. PostgreSQL stores the digest of that token. Only that browser session can poll its report.
2. `diligence/worker.py::claim` uses a row lock with `SKIP LOCKED` to take one queued job. An expiring lease allows recovery after a crash. Each claim increments the attempt number. `finish` checks the attempt again, preventing an old worker from publishing over a newer attempt.
3. `diligence/agent.py::run_agent` passes the question to `OpenAIProvider.turn` in `diligence/provider.py`. The model can ask for approved facts, retrieve filing passages, and choose a named formula. For example, it can read the two operating income observations, search the operations statement for the operating income row and MD&A for advertising, then call `calculate_metric` with `operating_bridge` and the two operating income IDs. The backend expands that recipe to the eight components. The actual live order is the model's decision. Each tool call and result is persisted in the run transcript.
4. `diligence/evidence.py::Ledger.call` validates the arguments and keeps results inside the current run. `diligence/finance.py::calculate` performs decimal arithmetic so scale, sign and rounding are reproducible. It returns a formula, input IDs, value, units and sources. The model refers to its result using a run-specific placeholder. Python can reproduce every displayed amount without asking the model again.
5. `diligence/evidence.py::verify` checks the typed draft, source excerpts, exact quoted text and calculation IDs. Numbers in prose must resolve to this run's calculations. A missing quote, unknown placeholder or unsupported period ends the run with **Insufficient evidence.** Provider or transport failure is reported separately. `package_report` adds deterministic exhibits after verifying the draft. The worker stores the report and its success status in one transaction.
6. `App.submit` polls `GET /analyses/{id}`. `Claim` turns a verified placeholder into a `Figure` button. `Evidence` shows the formula and source observations. React inserts prose as text. Click the small source arrow beside a sentence to read the cited filing words.

**Verification.** At f-155 and f-156, the reported numbers are 18,683 and 13,047 in USD thousands. (18,683 − 13,047) ÷ 1,000 = 5.636 million. The `bridge.change` calculation returns exactly 5.636. `tests/test_workflow.py::test_browser_submission_to_clickable_report` submits the question to a real FastAPI service, polls a PostgreSQL-backed job and opens the formula, inputs and filing link in Chromium. A labeled scripted provider drives the automated tool choices. The separately opt-in live test calls the provider with a server-side key. [Reported operating income](https://www.sec.gov/Archives/edgar/data/1837686/000183768625000024/vmeo-20241231.htm#f-155)

**Interpretation review of the saved brief.** The operations statement supports nearly flat sales, higher operating income, the reported marketing saving and the reported G&A increase. The MD&A advertising paragraph supports the explanation that Vimeo cut underperforming spend. The G&A paragraph ties the jump mainly to equity compensation following turnover in the comparison year. The operating cash and deferred revenue rows establish the positive cash-flow change and negative contribution. The filing does not quantify the customer retention effect of reduced advertising. That appears as a management question. The verifier checks quotation presence and numeric provenance. Human judgment is still necessary to decide whether an excerpt supports a causal explanation. [Management discussion](https://www.sec.gov/Archives/edgar/data/1837686/000183768625000024/vmeo-20241231.htm#i8cf7dd66ff02453c8ef395e8442b76b2_52)

**Interview question.** Why let the model choose tools when Python already has the numbers? **Model answer.** A reviewer can ask for a different metric or explanation. The model selects evidence and drafts a response for that question. Python controls the approved filing, does the arithmetic, checks the citations, and decides whether to publish.

## Two-minute walkthrough to rehearse

**Opening, 20 seconds.** “Vimeo earned more operating profit on essentially the same sales. Revenue fell about two hundred thousand dollars on a base above four hundred million. Operating income rose from $13.047M to $18.683M. Click the $5.636M improvement and you can see both reported inputs.”

**Bridge, 40 seconds.** “Reported marketing expense fell $31.618M. Management says it cut underperforming advertising and shifted toward organic acquisition. G&A rose $27.410M, mostly because of stock compensation. Click the marketing line in the bridge. Removing the SBC allocation from both years gives $27.941M of savings. I do the same for each affected expense, including the negative prior-year G&A allocation, then show the $20.663M increase in total SBC once. The bridge closes exactly.”

**Cash and quality of earnings, 30 seconds.** “Operating cash flow grew from $37.785M to $56.861M. Higher earnings and noncash add-backs helped. Advance subscription billing was a headwind in the current year. Its cash-flow line was negative $5.338M. The closing deferred revenue balances fell by $7.391M. Those figures answer different questions.”

**Decision and evidence, 30 seconds.** “Before underwriting the improvement, I would ask for acquisition cost, conversion and renewal data by cohort. I would also ask for recurring equity grant levels and a roll-forward from opening to closing deferred revenue. I can defend the historical bridge from the filing. I would need those operating details to defend a forecast.”
