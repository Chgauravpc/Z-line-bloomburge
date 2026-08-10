# Database Schema

Two SQLite files, split by durability class. See
[ARCHITECTURE.md](ARCHITECTURE.md) §6 for why.

| File | Contents | Rebuildable? | Gitignored |
|---|---|---|---|
| `zlcg.db` | Users, sessions, E2EE keys, message ciphertext | **No — irreplaceable** | yes |
| `ferc.db` | Regulatory data, raw + curated | **Yes, entirely** | yes |

---

## 1. `zlcg.db` — auth and messaging

Created by `db.py`.

> **This section is stale and has been for a while — read `server/db.py` for the real
> schema.** Two claims below were true when written and are not now. (1) "No migration
> system": P1-a added a versioned ladder and D1 moved it to a `schema_migrations` table on
> Postgres; there are nine migrations as of AUTH5, append-only, and `CREATE TABLE IF NOT
> EXISTS` is only migration 1's baseline. (2) The five tables listed are the original five —
> `user_profiles`, `auth_events`, `invite_codes`, `usage_counters`, `identity_key_history`,
> `watchlist_items`, `positions` and `demo_orders` have all landed since. The column list is
> corrected for AUTH5 below because a wrong KEY TYPE is the kind of error that gets written
> into a new query; the missing tables are left to `db.py` rather than duplicated here to go
> stale again.

```sql
-- AUTH5: users.id is a UUID (the Supabase Auth `sub`), not an integer, and so is every
-- column below that references it. DEFAULT gen_random_uuid() until a Supabase sign-in flow
-- writes the verified `sub` explicitly. There is NO foreign key to Supabase and cannot be --
-- identity and application data are two separate databases (docs/ARCHITECTURE.md §9).
users        (id UUID PRIMARY KEY, username UNIQUE, password_hash, created_at, app_role, is_active)
sessions     (token PRIMARY KEY, user_id UUID, created_at, expires_at, last_seen_at, ip, user_agent)
identity_keys(user_id UUID PRIMARY KEY, curve25519_key, ed25519_key, updated_at)
one_time_keys(id, user_id UUID, key_id, public_key, claimed DEFAULT 0, signature)
messages     (id, sender_id UUID, recipient_id UUID, msg_type, ciphertext, created_at, ...)
```

**`messages.ciphertext` is opaque to the server.** Olm encryption happens in the browser;
the server stores and routes bytes it cannot read. Do not add server-side search,
indexing, or preview over this column — it cannot work, and attempting it would mean
weakening the encryption.

**One-time keys are consumed exactly once.** `claimed` flips on claim; once exhausted,
`/api/keys/claim/{user}` returns a bundle with `oneTimeKey: null` rather than erroring.
Verified.

---

## 2. `ferc.db` — regulatory data

Migrations in `ferc_store.py:55`, `PRAGMA user_version`, append-only.
**Current version: 3.** `journal_mode=WAL`, `synchronous=NORMAL`.

Current row counts, VERIFIED 2026-07-19:

| Object | Rows |
|---|---:|
| `dataset_rows` | 54,982 |
| `datasets` | 34 |
| `entity_affiliates` | 10,809 |
| `ferc_entities` | 6,400 |
| `form1_facts` | 3,347 |
| `gen_assets` | 11,056 |
| `mbr_authorizations` | 3,897 |
| `schema_docs` | 71 |
| `schema_tables` | 6 |
| `v_affiliates` (view) | 10,777 |
| `v_company` (view) | 348 |
| `v_form1_annual` (view) | 1,128 |
| `v_gen_fleet` (view) | 3,685 |

### 2.1 Catalog and raw landing

```sql
-- One row per dataset in the FERC catalog.
-- The stable key is NAME, not id: FERC states dataset IDs change over time, so the id is
-- re-resolved every run and stored only to detect when it moves. See DATA-CONTRACTS §1.2.
CREATE TABLE datasets (
    name            TEXT PRIMARY KEY,   -- 'FERC Company Identifier Listing'
    data_asset      TEXT,               -- 'Company Registration'
    dataset_id      TEXT,               -- last resolved id -- NOT stable
    industry        TEXT,
    row_count       INTEGER,            -- from /details/
    last_updated    TEXT,               -- FERC's own timestamp, from /details/
    last_pulled_at  TEXT,
    last_error      TEXT,
    enabled         INTEGER NOT NULL DEFAULT 1
);

-- Raw landing. One row per source row, payload verbatim.
-- row_hash is the change-detection key: the API has no filter and no cursor, so every
-- pull is a FULL dataset and content-diffing is the only way to detect change.
CREATE TABLE dataset_rows (
    dataset_name    TEXT NOT NULL REFERENCES datasets(name),
    row_hash        TEXT NOT NULL,      -- sha256 of canonical JSON
    payload         TEXT NOT NULL,      -- source row, verbatim JSON
    first_seen_at   TEXT NOT NULL,
    last_seen_at    TEXT NOT NULL,
    PRIMARY KEY (dataset_name, row_hash)
);
```

**Soft-retain:** rows absent from a pull are **not** deleted, because a partial or failed
pull would otherwise destroy history. The cost is that a truncated response looks healthy
— which is why `has_more: true` is logged at ERROR.

**Do not drop `dataset_rows` to reclaim space.** It is what makes a projection bug
re-runnable without re-fetching. It is the reason this pipeline is repairable.

### 2.2 Curated projections

```sql
-- The FERC entity registry. This IS the FERC half of the entity-crosswalk problem.
-- ticker is NULL until mapped; most FERC entities are not listed companies.
CREATE TABLE ferc_entities (
    cid         TEXT PRIMARY KEY,   -- FERC Company Identifier, e.g. 'C000023'
    legal_name  TEXT NOT NULL,
    program     TEXT,
    industry    TEXT,
    ticker      TEXT,               -- NULL when not a listed entity
    map_method  TEXT,               -- 'manual' | 'exact' | 'fuzzy'
    map_conf    REAL,
    updated_at  TEXT NOT NULL
);

-- 18 CFR 35.36 upstream affiliate DISCLOSURE. NOT an ownership hierarchy.
-- parent_id_type is load-bearing: 'CID' = a FERC company, 'LEI' = an institution,
-- 'GID' = a NATURAL PERSON. Rendering these uniformly as "parent" asserts that Vanguard
-- owns Duke Energy Indiana. See DATA-CONTRACTS §1.5.
CREATE TABLE entity_affiliates (
    child_cid       TEXT NOT NULL,
    parent_cid      TEXT,           -- populated ONLY when parent_id_type = 'CID'
    parent_id       TEXT,
    parent_id_type  TEXT,           -- 'CID' | 'LEI' | 'GID'
    parent_name     TEXT NOT NULL,  -- kept raw; parent_cid may be unresolvable
    relationship    TEXT,
    rel_start_date  TEXT,
    rel_end_date    TEXT,
    updated_at      TEXT NOT NULL,
    PRIMARY KEY (child_cid, parent_name)
);

-- Market-based rate authorizations. docket_no is the only bridge into docket-land
-- available without eLibrary.
CREATE TABLE mbr_authorizations (
    cid              TEXT NOT NULL,
    docket_no        TEXT,          -- e.g. 'ER98-511', 'ER10-2566-000'
    tariff_eff_date  TEXT,
    category_status  TEXT,
    region           TEXT,
    cancel_docket_no TEXT,
    cancel_date      TEXT,
    updated_at       TEXT NOT NULL,
    PRIMARY KEY (cid, docket_no, region)
);

-- Generation, driven by Entities to Gen Assets (Gen Assets alone has no CID).
-- capacity_mw is the seller's ATTRIBUTED SHARE, not nameplate -- nameplate double-counts
-- co-owned plants.
CREATE TABLE gen_assets (
    cid         TEXT NOT NULL,
    asset_id    TEXT NOT NULL,
    asset_name  TEXT,
    eia_id      TEXT,
    asset_type  TEXT,               -- 'EIA' | 'FERC Asset'
    capacity_mw REAL,
    region      TEXT,
    fuel        TEXT,
    updated_at  TEXT NOT NULL,
    PRIMARY KEY (cid, asset_id)
);

-- Form 1, from PUDL. Long/narrow: adding a metric is an INSERT, not a migration.
-- respondent_id is NULL when multiple respondents rolled up. See DATA-CONTRACTS §2.4.
CREATE TABLE form1_facts (
    ticker        TEXT NOT NULL,
    respondent_id INTEGER,
    report_year   INTEGER NOT NULL,
    metric        TEXT NOT NULL,    -- 'total_revenue' | 'net_utility_plant' | 'total_capacity_mw'
    value         REAL,
    units         TEXT,             -- 'USD' | 'MW'
    source        TEXT NOT NULL,    -- 'pudl:nightly'
    loaded_at     TEXT NOT NULL,
    PRIMARY KEY (ticker, report_year, metric)
);

CREATE TABLE ingest_state (
    source TEXT PRIMARY KEY,        -- 'ferc_api' | 'pudl_form1'
    last_run_at TEXT, last_ok_at TEXT, last_error TEXT
);
```

### 2.3 AI-queryability layer

SQLite has no `COLUMN COMMENT`, so schema meaning must live in queryable tables if
anything other than a human is to read it.

```sql
CREATE TABLE schema_docs (
    table_name, column_name, data_type, description, example_value,
    enum_values,   -- JSON array when the column is a closed set
    source,        -- 'ferc_dictionary' | 'manual'
    updated_at,
    PRIMARY KEY (table_name, column_name)
);
CREATE TABLE schema_tables (
    table_name PRIMARY KEY, description,
    grain,         -- what ONE ROW means, e.g. 'one FERC entity'
    row_count, updated_at
);
```

Populated partly from FERC's own `/dictionary/` endpoint — free, authoritative
documentation — and partly by hand for curated tables.

Design rules, all applied above and all cheap now / expensive later:

1. **Names are prompt input.** `legal_name`, `capacity_mw`, `report_year` — never `nm`,
   `cap`, `yr`. The terse wire keys used elsewhere in this app (`t`, `n`, `chg`, `mc`) are
   bandwidth optimisations for the UI. **Do not carry that convention here.**
2. **Units in the column name.** `capacity_mw`, not `capacity`. Unit ambiguity is the most
   common silent numeric error in generated SQL.
3. **Closed sets are enumerated** in `schema_docs.enum_values`. An agent filtering
   `map_method = 'automatic'` when the real value is `'exact'` gets zero rows and reports
   "no data" — a wrong answer that looks correct.
4. **Views over joins** (§2.4). Generated SQL fails at multi-way joins far more often than
   at filters or aggregates.
5. **Raw JSON is a fallback, never the query surface.** `json_extract` over a text blob is
   exactly where text-to-SQL breaks down. Anything worth asking about gets promoted to a
   real column.

### 2.4 Views — the text-to-SQL safety net

| View | One row is | Notes |
|---|---|---|
| `v_company` | one mapped listed company | identity + affiliate/gen/MBR counts + total MW |
| `v_affiliates` | one disclosed affiliate relationship | **exposes `parent_id_type` — never render without it** |
| `v_gen_fleet` | one generating unit with owning ticker | `asset_label` coalesces name → `'EIA plant N'` → id |
| `v_form1_annual` | one company-year | pivots `form1_facts`; `rate_base` always NULL (gap) |

### 2.5 Access safety for model-generated SQL — `server/ferc_sql.py`

The copilot's `query_ferc_sql` tool executes SQL an LLM wrote. This is the only place in
the application that does. Four independent controls, strongest first, all implemented and
covered by `tests/test_ferc_sql.py`.

> **Correction (2026-07-20).** An earlier version of this section described a
> progress-handler timeout and an enforced `LIMIT` as if they existed. They did not — only
> `mode=ro` did. It also claimed the file split meant an agent "cannot reach `zlcg.db`'s
> password hashes." **That was false, and it was measured, not theorised:**
>
> ```python
> con = sqlite3.connect("file:ferc.db?mode=ro", uri=True)
> con.execute("ATTACH DATABASE 'zlcg.db' AS z")
> con.execute("SELECT count(*) FROM z.users").fetchone()   # -> 8. Password hashes.
> ```
>
> `mode=ro` constrains only the **main** database the connection opened. `ATTACH` opens a
> second handle that inherits none of that restriction, and *reading* is not the write that
> `mode=ro` and `PRAGMA query_only` guard against. The file split is only a control once
> `SQLITE_ATTACH` is denied.

1. **SQLite authorizer** (`ferc_sql._authorizer`) — default-deny, called by the VM before
   every action, with the object already resolved. Cannot be talked around by formatting,
   aliasing, or nesting, which is why it and not string inspection is the security boundary.
   - `SQLITE_ATTACH` / `SQLITE_DETACH` → **denied unconditionally.** This is the control
     that makes the file split real. `tests/test_ferc_sql.py` proves both that the attack
     works without it and that the authorizer stops it.
   - `SQLITE_READ` → only for `config.FERC_SQL_ALLOWED_OBJECTS` (the 5 curated tables and
     4 views). `dataset_rows`, `datasets`, `ingest_state`, `schema_docs`, `schema_tables`
     are denied.
   - Everything else — PRAGMA, transactions, all DDL/DML, `load_extension` → denied.
   - *Side effect worth knowing:* a recursive CTE materializes into a transient table, so
     the VM issues `SQLITE_READ` against the CTE's own name, which is not in the allowlist.
     Recursive CTEs are therefore denied, which independently blocks the classic
     `WITH RECURSIVE … n < 1e8` DoS. Relaxing the allowlist to permit arbitrary CTE names
     would silently remove that layer.
2. **Statement shape** — must start with `SELECT`/`WITH`; no `--` or `/*` (a trailing
   comment would neutralize the row-cap wrapper below); one statement only.
3. **Row cap** — the query is wrapped as `SELECT * FROM (…) LIMIT FERC_SQL_MAX_ROWS` (50),
   so it binds regardless of the model's own `LIMIT`. SQLite pushes that `LIMIT` down into
   the subquery, so a *streaming* query also stops early rather than being trimmed after
   the fact — the cap doubles as protection against a projecting cross join.
4. **Wall-clock timeout** — `conn.set_progress_handler(watchdog, 1000)` aborting past
   `FERC_SQL_TIMEOUT_SEC` (3.0s). This is what bounds work the row cap *cannot*
   short-circuit, notably aggregates over an unjoined product (`entity_affiliates ×
   gen_assets` is ~120M rows).

Every accepted query is logged at INFO before execution.

---

## 3. Rebuilding `ferc.db` from nothing

Fully recoverable. Nothing here is a source of truth.

```bash
rm ferc.db ferc.db-wal ferc.db-shm

# 1. Schema (also runs on server startup)
python -c "from server import ferc_store; ferc_store.init_ferc_db()"

# 2. Ingest + project — needs FERC_API_KEY. ~5 min, well inside the rate limit.
#    This mirrors main.refresh_ferc(), which is the canonical path.
python -c "
from server import ferc_client, ferc_project
cat = ferc_client.sync_catalog()
for name in ferc_project.V1_DATASETS:
    ferc_client.sync_dataset(name, cat[name])   # (name, dataset_id)
print(ferc_project.project_all())
"

# 3. Form 1 — needs a manual pudl.sqlite download (3.4 GB), or the Parquet
#    stand-in described in DATA-CONTRACTS §2.1.
python -m server.ferc_form1 --pudl-db path/to/pudl.sqlite
```

Expected end state: 6,400 entities, ~10,800 affiliates, ~11,000 gen assets, 3,347 Form 1
facts, 52 tickers with coverage.
