# NYSE+Nasdaq universe expansion — what shipped, what's verified, what the VPS has to answer

Branch: `worktree-feat+full-nyse-nasdaq-universe` (11 commits on top of `main` @ `79141de`,
PR #153). Written 2026-10-01 as a handoff: everything below this point was done and verified
in a local sandbox with no VPS access. The one real open question this document exists to
state plainly is in §3, and it can only be answered by actually running this on the VPS.

---

## 1. What this branch does

`server/config.py`'s `UNIVERSE` grew from 1,549 hand-curated tickers to **5,333** — all
NYSE + NYSE American + Nasdaq common stock, sourced from Nasdaq Trader's own Symbol Directory,
filtered to exclude ETFs, test issues, warrants, units, rights, preferred/preference shares,
bonds, corporate-trust-preferred vehicles, and closed-end funds. See `config.py`'s own
"CORRECTED 2026-09-29" comment above the universe list for the exact filtering history
(the first pass let 203 non-equity rows through; a second pass, cross-checked against Nasdaq's
real industry classification, caught and removed them).

## 2. The 11 commits, in order, each with what it actually found or fixed

1. **`cd7d75b`** — Expand `UNIVERSE` (1,549 → 5,536 at this point; corrected down later).
   Every new ticker minted a genuinely-random UUID in `security_ids.py`.
2. **`9f94804`** — Virtualize the universe/screener grid (`@tanstack/react-virtual`) — it was
   putting ~60k+ unvirtualized DOM nodes on the page at the new scale.
3. **`382902b`** — Re-measured the real bulk quote sweep standalone (no app, no DB):
   **482.6 s, 5,526/5,536 priced (99.8%)**. Raised `QUOTES_TIMEOUT_SEC` 420 s → 900 s on that
   real number, following this repo's own established ~1.9x headroom-over-cost ratio.
4. **`1e73a39`** — Ran the live-streaming shard soak test (62 shards, standalone, one real
   hour): 62/62 connected throughout, 2.77M ticks, one brief real disruption at the 58-minute
   mark (66 reconnects in ~60s, self-healed, read as a local network blip not Yahoo throttling
   — see `RUNBOOK.md` §10.2 for the full reasoning).
5. **`f3b4c0f`** — Found and fixed a real feature-parity gap: the Stock Analyser's ticker
   autocomplete (`analysis.tsx`) was hardcoded `.slice(0, 1600)` — harmless while 1,600 > 1,549,
   silently dropped ~71% of the universe once it grew past that.
6. **`fc6c715`** — **The correction.** 203 rows that passed the original filter were not
   actually common equity: 192 closed-end funds (verified by sponsor name AND Nasdaq's own
   "Trusts Except Educational Religious and Charitable"/"Investment Managers"/etc. industry
   tags, cross-checked against real REITs/banks/royalty trusts in the same sectors so those
   were NOT removed), 8 bonds/corporate-units, 2 trust-preferred vehicles. Final universe:
   **5,333**.
7. **`919115e`** — Extended FERC ticker coverage 52 → 66, every addition verified against the
   real, already-ingested FERC Company Identifier Listing (not guessed).
8. **`2433eb1`** — Found and fixed a real bug: Form 4 insider data (fetched on-demand per
   ticker, never swept for the whole universe) returned **zero rows for JPM, BAC, GS, MS, C**
   — verified live — because each bank's own routine filing volume filled the 40-row lookback
   window `fetch_insider_tables` was reading from. Fixed by reusing `filing_series`'s existing
   full-window-plus-atom-feed technique (already proven for 10-Ks). Two new tests.
9. **`c04b524`** — Ran the real, full app (Docker Postgres, real `uvicorn server.main:app`,
   60 stream shards, all 9 background sweeps, real `SEC_USER_AGENT`) for ~41 minutes straight.
   **This is §3 below.**
10. **`2ab53dd`** — Found and fixed 3 real gitleaks false positives (tickers literally named
    API/KEYY/WKEY tripping the generic-api-key rule) — same fix convention this file already
    used for the real KEY/KEYS ticker.

## 3. The real, open question — only the VPS can answer this

Section headers below refer to `docs/RUNBOOK.md`, where the full data lives (§10.1 quote-sweep
re-measurement, §10.2 shard soak, §10.3 the full-app run this section is about).

**What §10.3 found, running the real app locally for ~41 minutes with everything running at
once (quotes + fundamentals + earnings + SEC facts + SEC filings + news + 60 live-stream
shards, all from one IP):**

| Sweep | Result |
|---|---|
| SEC filings | 5,333/5,333 (100%) in ~16.3 min — solid, hits `data.sec.gov`, different upstream |
| SEC facts | 5,333/5,333 (100%) in ~17.5 min — same |
| Quotes | 1st cycle **timed out at 900s and was cancelled** (competing head-on with both SEC sweeps); cycles 2-3 succeeded at 643s/732s once SEC finished |
| Fundamentals | **did not complete in 41+ minutes** — vs. ~1.5-2 min at the old 1,513-ticker scale |
| Earnings | never started normally — hit its own 30-min "don't block forever" cap; 100+ tickers deferred to the next 24h cycle rather than completing |
| News | 300+ fetch failures logged |

This is `RUNBOOK.md` §4.1's already-documented "yfinance throttles under sustained load"
failure mode, reproduced empirically at the new scale under real concurrent load — not a new
failure, the same one, worse, because there is more concurrent demand on one IP than there was
at 1,513 tickers.

**Why this measurement might not transfer to the VPS, stated honestly rather than assumed
either way:**
- The local test machine had just run an hour-long streaming soak test against Yahoo
  immediately before this measurement — if that left any throttling state "warmed up," the
  local numbers are pessimistically biased. A genuinely fresh IP might do better, at least
  initially.
- Datacenter/hosting-provider IP ranges (Hostinger, where `srv1886360` lives) are sometimes
  treated *more* aggressively by anti-scraping systems than residential ones, not less — this
  could cut the other way.
- **This exact scenario has never been run on the actual VPS.** Everything above is a stand-in,
  specifically because VPS access wasn't available when it was done.

## 4. Everything else — verified against this repo's actual CI gates, all green

Matched against `.github/workflows/tests.yml` exactly, not approximated:

- `pytest -q` (real Postgres): **2,214 passed, 35 skipped, 0 failed**.
- Frontend: `tsc --noEmit` clean, `eslint .` clean (0 errors; 12 pre-existing warnings,
  none from this branch), `npm run build` clean, `npm test` 65 passed.
- `ruff check server/`: clean.
- `bandit -r server/ -lll` (the blocking high-severity check): clean.
- `gitleaks detect --no-git --redact --source .` (pinned v8.30.1, the exact binary/version CI
  uses): clean, after commit `2ab53dd`'s fix.
- `docker build . --build-arg GIT_SHA=...` + the same smoke test CI runs (container boots
  against a real Postgres with SEC/FERC/EIA/PUC/Embeddings disabled, `/api/healthz` and
  `/api/readyz` both 200, real SPA HTML served, no `sb_secret` string anywhere in the built
  bundle): all pass. (`--network host` doesn't map the same way on Docker Desktop for Windows
  as it does on the Linux CI runner — this was run with published-port networking instead;
  functionally equivalent, same image, same checks.)

**Two pre-existing, unrelated findings, not caused by this branch:** 2 mypy errors in
`server/routers/auth.py` (a file this branch never touches — confirmed via
`git log --oneline -- server/routers/auth.py` on this branch's commit range returning nothing)
and 19 pip-audit advisories against `pyjwt`/`httpx2`/`httpcore2` (pinned deps this branch never
touched; pip-audit is advisory-only on a PR per CI's own design anyway). Both would need fixing
on `main` independent of this work.

## 5. What the next session needs to do on the VPS

**Do not touch the live production container or database.** `srv1886360` is serving real
traffic through `zlcg` (the compose service name) against the real production Postgres. This
test must run alongside it, isolated, and be torn down afterward — the same `zlcg-smoke`
pattern CI's own `docker-build` job uses, just run on the real hardware instead of a CI runner
or a local dev machine.

1. **Get the branch onto the VPS.** It will have been pushed to a fork/branch on GitHub before
   this session starts (see the handoff prompt). Clone or fetch it into a scratch directory on
   the VPS — **not** `/root/srv` (that's the live compose stack) and not overwriting whatever
   `/root/build/zline` held from the 2026-09-10 deploy (`RUNBOOK.md` §11).
2. **Build a separately-tagged image** (`docker build --build-arg GIT_SHA=$(git rev-parse
   --short HEAD) -t zlcg-terminal:universe-test .`), the same way this document's own §4 did
   it locally.
3. **Run it on a different port, against a scratch database**, not the production one. Create a
   throwaway Postgres database (either a new one in the VPS's existing `srv-db-1` container, or
   a separate one-off container) and a real `ZLCG_SEC_USER_AGENT`. Leave the feature flags at
   their defaults (SEC/FERC/EIA/PUC all enabled this time — unlike CI's smoke test, this run
   needs the real sweeps to actually exercise the thing being tested).
4. **Let it run for at least an hour**, matching `RUNBOOK.md` §10's own protocol, and record the
   same table §10.3 above does: quote-sweep cycle times and pass/fail, fundamentals completion
   time (or non-completion), earnings throttle count, SEC facts/filings coverage and timing,
   news failure count. `curl http://127.0.0.1:<port>/api/healthz` for uptime, and grep the
   container's logs for `coverage [0-9]+/[0-9]+ tickers`, `refreshed quotes`, `refresh loop
   quotes failed`, `earnings scrape throttled` — the exact same greps §10.3 used.
5. **Compare against the table in §3 above.** If the VPS numbers hold up (quotes completes
   comfortably within 900s every cycle, fundamentals converges in a reasonable window), that's
   real evidence this is safe to take further. If they degrade the same way or worse, that
   confirms the risk is real and not a local-machine artifact, and the mitigation options named
   in the last conversation turn (lower `FETCH_CONCURRENCY`, stagger sweep start times, cap
   which tickers get live-streamed) need an actual decision before this goes anywhere near the
   live `zlcg` service.
6. **Write the result up as `RUNBOOK.md` §10.4**, in the same honest, numbers-first style as
   §10.1-§10.3 — including if the result is bad. A clean result is not the only acceptable
   outcome to report.
7. **Tear down the test container and scratch database** when done. Do not leave it running
   against the VPS's real network connection indefinitely.

## 6. Explicitly not this branch's job

Deciding `FETCH_CONCURRENCY`, sweep staggering, or live-stream scope is a real design decision
that depends on what §5 actually measures — this document does not pre-decide it, and neither
should the next session, before the VPS numbers are in hand.
