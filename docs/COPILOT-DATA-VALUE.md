# What SEC filing-text and FRED-notes injection add to the copilot

A concrete before/after: what the AI copilot could ground an answer in before this change, and
what the two new sources — **SEC filing prose** (`search_filings`) and a **FRED series reference**
(`fred-series.md`, reachable via `search_docs`) — let it answer that it could not before.

## The gap this fills

Every data tool the copilot had before returns **numbers and metadata**:

| Tool | What it returns |
|---|---|
| `get_quote` | live price, revenue, EPS, assets, shares — *figures* |
| `get_sec_detail` | filings list, Form 4 insider trades, segment revenue, subsidiaries — *structured rows* |
| `get_macro` | yield curve, fed funds, PCE, unemployment, GDP — *levels* |
| `get_world` | indices, FX, commodities, crypto — *levels* |
| `get_history` | start/end price, % change, high/low, volume — *figures* |
| `get_news` | headlines with source and date — *pointers* |
| FERC tools | capacity, authorizations by company — *structured rows* |
| `search_docs` | how the terminal itself works — *engineering docs* |

None of them can answer **what a company said, or why**. The revenue number is there; the
management explanation of *why* revenue moved, the risks the company itself flagged, the forward
commentary, the competitive framing — the narrative half of a 10-K/10-Q — was completely absent.
That prose is the highest-value primary source a finance user works from, and it was the one thing
the copilot could not reach.

## Before → after, in questions

**SEC filing text (`search_filings`)** — newly answerable:

| Question | Before | After |
|---|---|---|
| "What did NVDA's latest 10-K say about data-center demand?" | No source — could only recite revenue | Cited passage from the actual 10-K, in the company's words |
| "What supply-chain risks does AAPL flag in its filings?" | Nothing — risk factors are prose, not a field | The relevant Risk Factors passages, quoted with a filing citation |
| "How does the company describe its buyback strategy?" | Could report shares outstanding, not the rationale | The MD&A / capital-allocation language as filed |
| "What is management's tone on next-year guidance?" | Not available | Forward-looking passages, quoted (not endorsed) |

The rule that already governs every tool — *report only what the tool returned, with a citation*
— means these come back as **quoted, source-linked** company language, never the model's
paraphrase. That is exactly what a finance user needs: not "the model thinks," but "the filing
says, and here is where."

**FRED series reference (`fred-series.md`)** — newly answerable:

| Question | Before | After |
|---|---|---|
| "Is the PCE figure core or headline?" | The number, with no idea it is *headline* PCEPI | "Headline (all-items); core is a different series the terminal does not show" |
| "Is that GDP growth annualized?" | Just the % | "Yes — SAAR, the quarterly change compounded to a yearly pace" |
| "Is the fed funds number the Fed's target?" | The rate, ambiguously | "No — the effective market rate, not the FOMC target range" |

This is a smaller, bounded gain — it prevents the copilot from *misrepresenting* a macro number
it already had, rather than unlocking a new class of question. It is worth having because a
confidently mislabeled inflation or growth figure is a costly kind of wrong for this audience.

## Why it is affordable (the cost story)

Embedding a whole 10-K up front (~22K tokens per filing) blew a free embeddings tier's per-request
limit and made `search_filings` fail in practice. The reworked path caches each filing's text
**raw** (one fetch, no embedding cost), then at query time keyword-pre-filters to ~8 candidate
chunks and embeds **only those**, persisting the vectors so overlapping questions are free. Cost
tracks the *question*, not the document — which is what makes filing-text search viable without a
paid embeddings plan. See `docs/ARCHITECTURE.md` (RAG layer) and `server/rag_index.py`.

## Verdict

- **SEC filing text: high value.** It adds the one source category the copilot structurally
  lacked — qualitative, primary, source-cited — and it is the source a finance analyst most wants
  a grounded assistant to quote.
- **FRED notes: modest but cheap.** A guardrail against mislabeling numbers already on screen;
  it rides the existing doc-RAG with no new key or service.
