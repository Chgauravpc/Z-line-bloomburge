# Data Contracts

**This is the most expensive document in the repository.**

Every shape below was verified against the live source with a real credential. Nearly all
of them were guessed wrong first, from prose documentation that was accurate but
incomplete. If you rewrite the clients, rewrite them against *this*, not against the
vendor's prose.

Convention: **VERIFIED (date)** = observed on the wire. **ASSUMED** = inferred, not
exercised — treat as a latent bug.

---

## 1. FERC — `api.data.ferc.gov/v1`

**Auth:** `X-Api-Key: <40-char key>` header. A `?api_key=` query param also works but
leaks the key into access logs — do not use it.
**Rate limit:** 1,000 requests/hour, rolling. Watch `X-RateLimit-Remaining`.
**Licensing:** US Government Work, public domain. No redistribution restriction.

### 1.1 What the API is — and is not

Four endpoints over **34 datasets** (not 41, as some prose suggests).

| Endpoint | Returns |
|---|---|
| `GET /data-assets/` | Catalog: assets, each with nested datasets and their IDs |
| `GET /dataset/{id}/details/` | Row count, industry, last-updated, contact |
| `GET /dataset/{id}/data/` | The full dataset, all rows |
| `GET /dataset/{id}/dictionary/` | Column names/descriptions/types. Not present for every dataset; a 404 here is normal. |

**There is no eLibrary, no document search, no docket search, and no Form 1 in this API.**
Anyone planning against those needs a different source. Form 1 comes from PUDL (§2).

### 1.2 Three constraints that shape everything

1. **No filtering, no pagination, no cursor.** *"There is currently no ability to return a
   filtered subset of this data."* You take the whole dataset or nothing. Incremental
   per-company sync is impossible; the loop is bulk-download-and-diff.
2. **Dataset IDs change over time.** FERC states this explicitly. **Never hardcode an ID.**
   Resolve by dataset *name* from `/data-assets/` on every run. A stale hardcoded ID does
   not error — it silently loads a different dataset.
3. **Request budget is generous; payload budget is not.** 34 datasets × 3 calls/day ≈ 102
   requests against a 1,000/hour ceiling. The real cost is bytes. Call `/details/` for
   `row_count` *before* `/data/` and refuse anything over `FERC_MAX_DATASET_ROWS`.

### 1.3 Wire shapes — VERIFIED 2026-07-19

**This is where the guesses failed.** The catalog uses **hyphenated** keys; the original
parse used underscores and camelCase and found **0 of 34** datasets.

`GET /data-assets/`
```jsonc
{
  "data-assets": [                     // NOT "data_assets", NOT "dataAssets"
    {
      "title": "Market-Based Rate Database",
      "data-sets": [                   // NOT "datasets", NOT "dataSets"
        { "id": "12", "title": "Entities to Entities",
          "url": "...", "description": "..." }
      ]
    }
  ]
}
```

`GET /dataset/{id}/details/` — **the two fields you want live at different depths:**
```jsonc
{
  "metadata": [ { "industry": "Electric", "last-updated": "2026-07-19" } ],
  "row_count": 21287                   // top level, NOT inside metadata
}
```
`ferc_client.fetch_details` therefore **merges** rather than descends, with outer keys
winning. Descending into `metadata[0]` alone loses `row_count`; reading the top level
alone loses `last-updated`.

`GET /dataset/{id}/data/` — rows are under `row_data`. Missing this returned **0 rows**
from every pull.
```jsonc
{ "row_data": [ { ... }, { ... } ], "has_more": true|false }
```

**`has_more: true` is logged at ERROR level.** The store soft-retains rows (absent rows are
not deleted), which means a truncated pull looks healthy — the row count barely moves and
nothing errors. Loud logging is the only signal.

`GET /dataset/{id}/dictionary/` — a **bare JSON list**, not an object with an envelope.

### 1.4 Dataset inventory — VERIFIED 2026-07-19

695,051 rows total. Largest single dataset 220,432. All within the 500,000 ceiling.

| Rows | Data asset | Dataset | Ingested |
|---:|---|---|:--:|
| 220,432 | Form 556 | Upstream (Indirect) Ownership | |
| 51,283 | Form 556 | Affiliated Small Power Production QFs | |
| 48,177 | Form 556 | Direct Ownership | |
| 47,051 | Form 556 | Topping-Cycle Thermal Host | |
| 46,613 | Form 556 | Bottoming-Cycle Thermal Host | |
| 46,608 | Form 556 | FERC Form 556 | |
| 45,066 | MBR | Entities to PPAs | |
| 28,807 | MBR | MBR Category Status | |
| 24,835 | MBR | Entities to Vertical Assets | |
| 22,251 | Form 552 | Form 552 Page 3 | |
| **21,287** | MBR | **Entities to Entities** | ✅ |
| **20,095** | MBR | **Entities to Gen Assets** | ✅ |
| 12,631 | Form 552 | Form 552 Master Table | |
| 6,620 | MBR | MBR Mitigations | |
| **6,400** | Company Registration | **FERC Company Identifier Listing** | ✅ |
| **4,466** | MBR | **MBR Authorizations** | ✅ |
| **2,746** | MBR | **Gen Assets** | ✅ |
| ~28,000 | Annual Charges | 11 fee-accounting tables | |
| 238 | NEPA | Pending Infrastructure Projects | |
| 105 | Info Collections | Approved | |

Ingesting the rest is mechanically trivial (~half a day) and semantically expensive — see
§1.6.

### 1.5 Semantics that changed the data model

Two findings that were not spelling issues. Both would have shipped confident falsehoods.

#### "Entities to Entities" is NOT an ownership hierarchy

It is an **18 CFR 35.36 upstream affiliate disclosure**. Of 21,287 rows:

| Rows | `reportable_entity_id_type_cd` | Meaning |
|---:|---|---|
| 11,130 | `GID` | a **natural person** |
| 9,556 | `LEI` | an institution (asset managers, banks) |
| 601 | `CID` | an actual FERC company |

Modelling this as parent→child would have had the terminal assert that **Vanguard is Duke
Energy Indiana's parent company**, and that a named private individual is a parent company.

**Mitigation, and it must be preserved:** the ID type is stored, exposed through
`v_affiliates`, and labelled per row in the UI (`affiliated company` / `institutional
holder` / `individual`). `parent_cid` is populated **only** when the type is `CID`.

Also: 10,411 of 21,287 rows are historical (inactive or end-dated). These are dropped from
the projection rather than presented as current.

#### "Gen Assets" cannot attribute a generator to an owner

It has **no CID column**. Ownership comes from **Entities to Gen Assets**, joined:

```
Entities_to_Gen_Assets.FERC_Gen_Asset_ID  →  Gen_Assets.Gen_Code
```

VERIFIED: **3,293 of 3,293 rows match** on this join. The numeric ID column that looks like
the obvious key matches **zero**.

Capacity comes from `Capacity_Rating_Adjusted` — the seller's *attributed share* — not
nameplate. Using nameplate double-counts every co-owned plant.

#### Real-world validation

EXC returning 0.7 MW looks like a bug and is correct: Exelon has been pure T&D since the
2022 Constellation spin-off, and CEG separately shows 22.3 GW. The pipeline reproduced a
corporate event nobody encoded.

### 1.6 Column names — VERIFIED 2026-07-19

The actual names, not the plausible ones. Constants in `ferc_project.py:43-91`.

| Purpose | Real column |
|---|---|
| CID | `CID`, or `Reporting_Entity_CID` in relation tables |
| Legal name | `Organization_Name` |
| Affiliate child | `Reporting_Entity_CID` |
| Affiliate parent name | `Reportable_Entity_Name` |
| Affiliate parent ID | `Reportable_Entity_ID` |
| **Affiliate ID type** | `Reportable_Entity_ID_Type_Cd` |
| MBR docket | `Authorization_Docket_Number` |
| Gen asset key | `Gen_Code` (e.g. `FA00001370`) |
| Gen join key | `FERC_Gen_Asset_ID` |
| Attributed capacity | `Capacity_Rating_Adjusted` |

---

## 2. PUDL — FERC Form 1

**Source:** Catalyst Cooperative, `data.catalyst.coop`. Free, no credentials, AWS Open
Data Registry. Covers both Form 1 eras — DBF (1994–2020) and XBRL (2021–present).

**Not in the FERC API.** Hand-rolling this ETL is ~2 weeks and less correct: two
taxonomies, a mid-stream migration, dimensional XBRL contexts, respondent-id churn.

### 2.1 Download options — VERIFIED 2026-07-19

| Artifact | Size | Use |
|---|---:|---|
| `nightly/pudl.sqlite.zip` | **3.40 GB** | Production loads |
| `stable/pudl.sqlite.zip` | 3.36 GB | Pinned loads |
| `nightly/<table>.parquet` | 18 KB – 7.5 MB | **Testing.** Per-table, same bucket. |

The five tables this loader needs total **~19 MB as Parquet**. Building a stand-in SQLite
from those is enough to verify every table name, column name and value taxonomy — it is
how the loader was corrected without a 3.4 GB download. Requires `pyarrow` (dev-only; not
in `requirements.txt`).

### 2.2 Table names — VERIFIED 2026-07-19

PUDL renamed its tables around 2023. **All four original respondent-table guesses 404.**

| Purpose | Real table |
|---|---|
| Respondent identity | `core_pudl__assn_ferc1_pudl_utilities` |
| Income statement | `out_ferc1__yearly_income_statements_sched114` |
| Utility plant | `out_ferc1__yearly_utility_plant_summary_sched200` |
| All plants (capacity) | `out_ferc1__yearly_all_plants` |
| Steam plants only | `out_ferc1__yearly_steam_plants_sched402` |

`out_ferc1__yearly_all_plants` unions steam, hydro, pumped storage and small plants. The
steam-only table silently undercounts any utility with meaningful hydro or renewables —
it returns a number, just the wrong one.

### 2.3 PUDL models Form 1 as LONG tables — the critical finding

There is **no `total_operating_revenues` column.** The income statement has *one* value
column and a tag column:

```
out_ferc1__yearly_income_statements_sched114
  dollar_value    ← the only value column
  income_type     ← 60+ values: revenues, every expense line, AND calculated subtotals
  utility_type    ← 'total' | 'electric' | 'gas' | 'common' | 'other1..4'
```

`SUM(dollar_value)` ungrouped adds revenue to expenses to subtotals and produces a number
that still looks like money. `utility_plant_summary` has the identical shape via
`utility_plant_asset_type` / `ending_balance`.

**Required filters, VERIFIED to yield exactly one row per (utility, year) — 0 duplicate
groups:**

| Metric | Table | Value | Filters |
|---|---|---|---|
| `total_revenue` | income_statements | `dollar_value` | `income_type='operating_revenues'`, `utility_type='total'` |
| `net_utility_plant` | utility_plant_summary | `ending_balance` | `utility_plant_asset_type='utility_plant_net'`, `utility_type='total'` |
| `total_capacity_mw` | all_plants | `capacity_mw` | none — SUM across plants is correct |

`utility_type` is not optional: omitting it counts a combination utility once per type and
again in the `total` rollup. PG&E 2023 reads **$28.3 B** total vs **$21.0 B** electric-only;
the difference is its gas business.

Filters are **required, not best-effort**. If a declared filter column is absent, the
metric is skipped with a warning rather than aggregating across the dimension it meant to
pin — see `ferc_form1.py:extract_metric`.

### 2.4 Form 1 is filed per operating company, not per holdco

**The most dangerous defect found in this pipeline.** `form1_facts` is keyed
`(ticker, report_year, metric)`, but Duke files as **eight** respondents (Carolinas,
Progress, Florida, Indiana, Ohio, Kentucky, and two merchant LLCs); Alliant files as
Wisconsin Power and Light plus Interstate Power.

Without a rollup, the upsert resolved this by **last write wins** — discarding **5,186 of
8,533 facts** and reporting one arbitrary subsidiary's revenue as the company's.

`ferc_form1.consolidate()` sums across respondents. SUM is correct for all three metrics.
`respondent_id` is retained only when exactly one respondent contributed; a rollup sets it
`NULL` rather than misattributing the total to one filer.

### 2.5 Form 1 is NOT GAAP

It uses the **Uniform System of Accounts**. Figures will not tie to the 10-K numbers in
`sec:facts`, and the rollup above compounds this: it is a sum of *regulated subsidiaries*
with **no intercompany elimination**, and unregulated affiliates file no Form 1 at all.

DUK 2023: **$27.4 B** here vs **~$29.1 B** GAAP. That gap is expected and correct.

**Never render Form 1 and SEC figures in one table.** The UI carries a mandatory label:
`// FERC Form 1 (Uniform System of Accounts) — not comparable to GAAP financials`.

### 2.6 Current load — VERIFIED 2026-07-19

438 respondents → 124 mapped to tickers → 8,533 respondent-facts → **3,347 consolidated
facts across 36 tickers, 1994–2025**.

`rate_base` is exposed by `v_form1_annual` but **never populated** — no metric defines it.
Known gap.

---

## 3. Ticker mapping

`ferc_project.TICKER_PREFIXES` + `ticker_for()`. Explicit prefix match, `map_method='manual'`.
Deliberately **not** a fuzzy matcher. Unmapped entities are retained with `ticker IS NULL`.

### 3.1 Two coverage gaps, both found in production

**Operating companies named for their state.** AEP's subsidiaries are Appalachian Power,
Ohio Power, Public Service Company of Oklahoma, Kentucky Power — none contain "AEP". Same
for Ameren's Union Electric and Berkshire Hathaway Energy's four utilities. Fixing this
recovered ~124 GW; unmapped capacity fell 65% → 55%.

**FERC is not only an electricity regulator.** It sets interstate oil pipeline rates under
the ICA and gas pipeline rates under the NGA. The map was built from electric holdcos, so
XOM reported "no FERC data" while six ExxonMobil entities sat unmapped in the registry.
Adding XOM CVX COP PSX MPC VLO WMB OKE KMI TRGP OXY DVN attributed 71 entities; tickers
with FERC coverage went 40 → 52.

### 3.2 Prefix matching traps — pinned by tests

`ticker_for` matches `name.startswith(p)` or `f" {p}" in name`. Loose prefixes claim real,
unrelated companies:

| Tempting prefix | Would wrongly claim |
|---|---|
| `mobil` | Mobile Energy LLC; The Mobile Grid |
| `devon` | **Devon Power LLC — an NRG plant in Connecticut**; Devonshire Energy LLC |
| `williams` | **Mountrail-Williams Electric Cooperative — member-owned**; Williamsburg Energy Storage |
| `marathon` | Marathon Oil vs Marathon Petroleum — separate companies sharing a name until COP absorbed the former in 2024 |

The trailing space in `"williams "` is load-bearing.
`tests/test_ferc_project.py::test_lookalike_names_are_not_claimed_by_a_ticker` pins all
seven. **Do not relax these prefixes.**

### 3.3 Coverage is uneven by design

| Ticker group | What FERC has |
|---|---|
| Electric utilities (DUK, SO, AEP…) | Entities, affiliates, MBR authority, fleet, Form 1 |
| Refiners (XOM 1,110 MW; OXY 1,792 MW; CVX 639 MW) | Entities + real on-site cogeneration |
| COP, PSX, MPC | Registry + MBR only, no generation |
| Pure midstream (VLO, WMB, OKE, KMI, TRGP) | **Registry identity only** |

A KMI panel showing only an entity block is **complete, not broken** — the MBR datasets
describe power *sellers*, and a gas pipeline sells no electricity.

Remaining unmapped capacity is genuinely unmappable: co-ops, municipals, project SPVs, and
foreign-parented utilities (Emera, Fortis, National Grid file 40-F/20-F, which the SEC
overlay does not parse).

---

## 4. OpenRouter

**Endpoint:** OpenAI-shaped chat-completions. **Auth:** `Authorization: Bearer sk-or-v1-…`.
Headers `HTTP-Referer` and `X-Title` are sent for attribution.

| Fact | Detail |
|---|---|
| Free tier | **50 requests/day per ACCOUNT**, 20/min. A one-time $10 purchase raises it to 1,000/day. |
| Shared limit | The key is server-side, so the cap is shared by every user. |
| 200 ≠ success | Upstream provider failures return `{"error": ...}` in a **200** body. |
| 429 | Carries `retry_after_seconds`; surfaced as `LLMRateLimitError`. |
| Free model slugs | **Withdrawn without notice.** `qwen/qwen3-235b-a22b:free` began returning "This model is unavailable for free". |

**Current model:** `nvidia/nemotron-3-super-120b-a12b:free`, with automatic failover to
`LLM_MODEL_FALLBACK` (`openai/gpt-oss-20b:free`). When the primary returns **HTTP 404** —
the shape a withdrawn `:free` slug takes — `llm.run_tools` retries the round on the
fallback and stays on it for the rest of the loop (`llm._model_chain`). Set the fallback to
`""` to opt out. A 200-body `{"error":...}` envelope does **not** trigger failover — only a
real 404 does — so a merely-congested provider is not mistaken for a withdrawn model.

Model selection is a product decision, not just a cost one: `openai/gpt-oss-20b:free`
produced `+ $ Jude? 0.14` where a price change belonged. Garbled numeric output is
disqualifying in a terminal people read prices off — which is why it is the *fallback*, not
the default. A garbled answer still beats a `COPILOT ERROR` when the primary has vanished.

Transient `ConnectionError`s and `Timeout`s to OpenRouter are retried **once** (the retry
counts against the daily budget); any other exception is a bug in our request and is not
retried. A 200-body upstream `502`/`503` (free-tier capacity exhausted) is also retried
once.

### 4.1 The modeling copilot's contract with the model

`/api/model/chat` shares this key and this budget, but not the trust model. The AI console
lets the model write prose containing numbers; the modeling copilot produces a **spreadsheet**,
where a number in a cell reads as computed whether or not anything computed it.

So the contract there is structural rather than instructional: the model's only route to the
file is `build_model(spec)`, and a spec has **no field for a derived value** — no subtotal, no
margin, no EBIT, no free cash flow, no enterprise value. Those are Excel formulas written by
`server/modeling/`. A spec short of an input comes back as `MISSING INPUTS` listing what to
ask the user for, and no workbook is produced. Uploaded figures and SEC seeds are passed
through verbatim with the user's own labels.

Practical consequence for anyone changing that code: **never add a spec field that accepts a
computed figure**, however convenient. `tests/test_modeling_engine.py` fails the build if a
section or assumption key ever collides with a derived-row key. See [MODELING.md](MODELING.md).

---

## 5. yfinance

Unofficial. No contract, no SLA. Two paths:

| Path | Module | Behaviour |
|---|---|---|
| Bulk quotes | `yf_client.py` | 1,513 tickers, ~216 s healthy (measured 2026-07-24) |
| WebSocket ticks | `stream_client.py` | ~17 shards × ~90 symbols |

**Rate limiting is per client, not per request.** Once one ticker returns 429 the rest are
about to. `_Throttle` (`main.py:45`) backs off globally rather than letting each worker
discover the wall independently.

Under sustained polling, yfinance degrades into mass
`possibly delisted; no price data found` responses for tickers that are plainly not
delisted. This is throttling wearing a misleading error message. See
[RUNBOOK.md](RUNBOOK.md) §Degradation.

**Market-closed behaviour:** the WebSocket connects and stays silent; `symbols_live: 0` and
`ticks: 0` on a weekend are correct, not a fault. Poll values are the last close and are
identical between sweeps — the cache timestamp advances while values do not.

---

## 6. SEC EDGAR

**Auth:** none, but a descriptive `User-Agent` is **mandatory**, set via `ZLCG_SEC_USER_AGENT`
(`config.SEC_USER_AGENT`). Requests without it are blocked (403). The default is empty, not a
shipped address — `sec_client.available()` requires it, so an unset value disables the SEC
overlay rather than sending a contact nobody chose.

CIK map covered **524/524** of the original universe. The universe has since grown to
1,513 tickers (S&P Composite 1500); the added mid- and small-caps are SEC filers and
should resolve, but per-ticker CIK coverage on the new names has **not** been re-verified
against a running system — treat 1,513/1,513 as expected, not measured. Company facts and
recent filings (40/ticker) are overlaid onto the universe payload as their own fields
(`epsFiled`, `revAnnual`, and so on) rather than taking precedence over yfinance's — `eps`
on `/api/universe` is always the yfinance figure tied to the earnings calendar's `eDate`,
never overwritten by a same-named SEC figure from a different period. That override used to
let a stale filed EPS print in the earnings column beside a future date and read as an
already-reported beat; see routers/universe.py. `routers/copilot.py`'s `get_quote` tool
still applies the older SEC-takes-precedence rule for its own `eps` field (with a basis note
attached when it does), so the copilot and the panel can currently state different EPS
figures for the same ticker — worth reconciling, not yet done.

**Known remap:** XOM's ticker maps to CIK `0002115436`, which files no financials; the
client remaps to `0000034088`. Logged at INFO on every startup.

Foreign private issuers (Emera, Fortis, National Grid) file 40-F/20-F, which this overlay
does **not** parse. Those tickers are excluded from the universe for that reason.

### 6.1 Filing text as a RAG corpus

`search_filings` retrieves the **text** of a company's latest 10-K and 10-Q (`SEC_RAG_FORMS`)
so the copilot can answer what a filer *said*, not just its numbers. It is **query-first** to
bound embedding cost. The primary document is fetched on demand the first time a ticker is asked
about, converted to plain text (`sec_client._filing_to_text`, block-aware so paragraphs
survive), chunked to `RAG_CHUNK_CHARS`, and cached in `rag.db` **raw** (no embedding) keyed by
accession number — so a new filing adds chunks without duplicating old ones, and
`SEC_RAG_MAX_CHUNKS_PER_TICKER` caps how much one company can store. Then, per query, a keyword
pre-filter narrows the filing's chunks to `RAG_SEC_PREFILTER_K` candidates and **only those are
embedded** before the cosine rank; the vectors are written back so overlapping questions reuse
them. Embedding a whole 10-K up front (~22K tokens) exceeds a free embeddings tier's per-request
budget — embedding a handful of query-relevant chunks does not.

**Contract for consumers:** this text is the issuer's **own as-filed words** — self-authored,
often promotional, and as old as the filing. The system prompt requires the copilot to
attribute ("NVDA's 10-K says…"), never to endorse. Treat a retrieved passage as a quotation,
not a verified fact.

## 7. Embeddings (RAG retrieval)

`search_docs` and `search_filings` retrieve by cosine similarity over embeddings from an
**OpenAI-compatible** provider (`config.EMBEDDINGS_API_URL` / `config.EMBEDDINGS_MODEL`;
currently Voyage `voyage-3.5-lite`), keyed by `EMBEDDINGS_API_KEY` (or `OPENAI_API_KEY`), read
at call time. Vectors are cached in `rag.db` with the model id per row, so changing the model
invalidates old vectors cleanly (a filing chunk whose vector is from a superseded model is
re-embedded on demand).

**Degrade contract:** no key → `search_docs` falls back to `docs_index` keyword search and
`search_filings` **keyword-ranks the cached filing text** instead of embedding it — both still
answer, they just lose semantic matching, and `search_filings` remains advertised (gated on
`SEC_ENABLED`, not on the embeddings key). The copilot never hard-fails on a missing embeddings
key; it loses semantic matching, not the tool. This mirrors every other subsystem's "missing
key disables the feature, not the terminal" rule. Embeddings bill a different provider than
OpenRouter, so they are **not** counted against the copilot's daily request budget.
