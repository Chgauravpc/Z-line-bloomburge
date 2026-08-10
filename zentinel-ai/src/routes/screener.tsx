import { createFileRoute } from "@tanstack/react-router";
import { memo, useEffect, useMemo, useRef, useState } from "react";
import { AppShell } from "@/components/app-shell";
import { useUniverse } from "@/hooks/use-universe";
import { useProfile } from "@/hooks/use-profile";
import { useQuoteStream } from "@/hooks/use-quote-stream";
import { useWatchlist } from "@/hooks/use-watchlist";
import { fmtCompact, fmtNum } from "@/lib/format";
import type { UniverseItem } from "@/lib/repositories/types";
import {
  CAP_BANDS,
  CAP_BAND_TITLES,
  MOVE_FILTERS,
  PE_FILTERS,
  toggleSort,
  type CapBandKey,
  type MoveKey,
  type PeKey,
  type SortDir,
} from "@/lib/market-filters";
import {
  SortableTh,
  SectorLabel,
  WatchStarButton,
  TickerLink,
  SearchBox,
  LabeledSelect,
} from "@/components/market-table-bits";

export const Route = createFileRoute("/screener")({
  head: () => ({
    meta: [
      { title: "Screener · Z Terminal" },
      {
        name: "description",
        content: "Filter the live 1,513-name universe by sector, market cap, day change and P/E.",
      },
      { property: "og:title", content: "Screener · Z Terminal" },
      { property: "og:description", content: "Live equity screener over the full ZLCG universe." },
    ],
  }),
  component: ScreenerPage,
});

/**
 * A real screener over the live universe.
 *
 * This used to be eight hardcoded rows with invented "AI signal" tags and frozen prices.
 * It now runs the criteria below across the same 1,513-name set the Universe tab shows,
 * re-priced from the quote stream -- so a filter actually discovers names, and every number
 * is live. There is deliberately no "signals" column: sentiment/flow/8-K scanning is a
 * backend pipeline that does not exist, and a decorative tag claiming otherwise was the
 * whole problem with the old version.
 *
 * Filter definitions and table pieces are shared with universe-table.tsx via
 * lib/market-filters.ts and components/market-table-bits.tsx -- see those files' docstrings
 * for why: this page and OVERVIEW render the same data and had drifted into duplicated (and
 * in one case incorrect -- the page title used to be a hardcoded string regardless of which
 * cap band was selected) copies of the same filters.
 */

type SortKey = "t" | "p" | "chg" | "mc" | "pe";
type ScreenerRow = UniverseItem & { price: number; chg: number };

const MAX_ROWS = 400;
const DEFAULT_CAP: CapBandKey = "Small & Mid · <$10B";

function ScreenerPage() {
  const { data: universe } = useUniverse();
  const quotes = useQuoteStream();
  const { symbols: watched, toggle: toggleWatchlist } = useWatchlist();
  const watchedSet = useMemo(() => new Set(watched), [watched]);

  const [q, setQ] = useState("");
  const [sector, setSector] = useState("All");
  const [cap, setCap] = useState<CapBandKey>(DEFAULT_CAP);
  const [move, setMove] = useState<MoveKey>("All");
  const [pe, setPe] = useState<PeKey>("All");
  const [sort, setSort] = useState<{ key: SortKey; dir: SortDir }>({ key: "mc", dir: "desc" });

  const sectors = useMemo(
    () => ["All", ...Array.from(new Set((universe ?? []).map((r) => r.s))).sort()],
    [universe],
  );

  // A sector from the profile is applied ONCE, as a starting point, and only while the filter is
  // still untouched. A pre-applied filter genuinely removes rows -- unlike a tab order -- so it
  // has to be visible and escapable: the select shows the value, "Clear filters" resets it, and
  // the line under the heading says where it came from. Re-applying it after the user changed it
  // would be the terminal arguing with them.
  const { data: profile } = useProfile();
  const profileSector = profile?.defaults?.screener?.sector;
  const appliedProfileSector = useRef(false);
  const [fromProfile, setFromProfile] = useState(false);

  useEffect(() => {
    if (appliedProfileSector.current || !profileSector) return;
    if (!sectors.includes(profileSector)) return;
    appliedProfileSector.current = true;
    if (sector !== "All") return; // the user got there first; leave them alone
    setSector(profileSector);
    setFromProfile(true);
  }, [profileSector, sectors, sector]);

  // Re-price every name off the live stream, the same way the portfolio tab does, then keep
  // only rows that clear every active filter.
  const priced = useMemo<ScreenerRow[]>(() => {
    return (universe ?? []).map((r) => {
      const live = quotes[r.t];
      return { ...r, price: live?.price ?? r.p ?? 0, chg: live?.chg ?? r.chg ?? 0 };
    });
  }, [universe, quotes]);

  const filtered = useMemo(() => {
    const needle = q.trim().toLowerCase();
    const rows = priced.filter(
      (r) =>
        (sector === "All" || r.s === sector) &&
        CAP_BANDS[cap](r.mc) &&
        MOVE_FILTERS[move](r.chg) &&
        PE_FILTERS[pe](r.pe) &&
        (needle === "" || r.t.toLowerCase().includes(needle) || r.n.toLowerCase().includes(needle)),
    );

    const dir = sort.dir === "asc" ? 1 : -1;
    const read = (r: ScreenerRow): number | string | null =>
      sort.key === "t"
        ? r.t
        : sort.key === "p"
          ? r.price
          : sort.key === "chg"
            ? r.chg
            : sort.key === "mc"
              ? r.mc
              : r.pe;
    rows.sort((a, b) => {
      const av = read(a);
      const bv = read(b);
      if (av == null && bv == null) return 0;
      if (av == null) return 1; // nulls always last
      if (bv == null) return -1;
      if (typeof av === "string" || typeof bv === "string") {
        return String(av).localeCompare(String(bv)) * dir;
      }
      return (av - bv) * dir;
    });
    return rows;
  }, [priced, q, sector, cap, move, pe, sort]);

  const shown = filtered.slice(0, MAX_ROWS);
  const onSort = (key: SortKey) => setSort((s) => toggleSort(s, key, key === "t" ? "asc" : "desc"));

  const reset = () => {
    setQ("");
    setSector("All");
    setCap(DEFAULT_CAP);
    setMove("All");
    setPe("All");
    setFromProfile(false);
  };

  const anyFilter =
    q !== "" || sector !== "All" || cap !== DEFAULT_CAP || move !== "All" || pe !== "All";

  return (
    <AppShell aiContext="Screener · Live universe">
      <div className="mb-5 flex flex-wrap items-end justify-between gap-3">
        <div>
          <div className="text-[10px] font-semibold tracking-[0.2em] text-primary uppercase">
            Screener
          </div>
          <h1 className="mt-1 text-2xl font-semibold tracking-tight">{CAP_BAND_TITLES[cap]}</h1>
          <p className="mono mt-1 text-[11.5px] text-muted-foreground">
            {filtered.length} of {priced.length} names
            {filtered.length > MAX_ROWS ? ` · showing top ${MAX_ROWS}` : ""} · live prices
            {fromProfile && sector !== "All" ? ` · ${sector} from your profile` : ""}
          </p>
        </div>
        {anyFilter && (
          <button
            onClick={reset}
            className="h-8 rounded-md border border-hairline bg-card px-3 text-[11.5px] text-muted-foreground hover:text-foreground"
          >
            Clear filters
          </button>
        )}
      </div>

      <div className="mb-3 flex flex-wrap items-end gap-2">
        <SearchBox value={q} onChange={setQ} placeholder="Symbol or name" widthClassName="w-44" />
        <LabeledSelect label="Sector" value={sector} onChange={setSector} options={sectors} />
        <LabeledSelect
          label="Cap"
          value={cap}
          onChange={(v) => setCap(v as CapBandKey)}
          options={Object.keys(CAP_BANDS)}
        />
        <LabeledSelect
          label="Move"
          value={move}
          onChange={(v) => setMove(v as MoveKey)}
          options={Object.keys(MOVE_FILTERS)}
        />
        <LabeledSelect
          label="P/E"
          value={pe}
          onChange={(v) => setPe(v as PeKey)}
          options={Object.keys(PE_FILTERS)}
        />
      </div>

      <section className="overflow-hidden rounded-lg border border-hairline bg-card">
        <div className="overflow-x-auto">
          <table className="w-full">
            <caption className="sr-only">Screener results</caption>
            <thead className="bg-surface/60 text-[10px] font-medium tracking-wider text-muted-foreground uppercase">
              <tr className="hairline-b">
                <th scope="col" className="w-8 px-2 py-2" />
                <SortableTh
                  label="Symbol"
                  active={sort.key === "t"}
                  dir={sort.dir}
                  onClick={() => onSort("t")}
                  align="left"
                />
                <th scope="col" className="px-4 py-2 text-left font-medium">
                  Sector
                </th>
                <SortableTh
                  label="Price"
                  active={sort.key === "p"}
                  dir={sort.dir}
                  onClick={() => onSort("p")}
                  align="right"
                />
                <SortableTh
                  label="Chg %"
                  active={sort.key === "chg"}
                  dir={sort.dir}
                  onClick={() => onSort("chg")}
                  align="right"
                />
                <SortableTh
                  label="Mkt Cap"
                  active={sort.key === "mc"}
                  dir={sort.dir}
                  onClick={() => onSort("mc")}
                  align="right"
                />
                <SortableTh
                  label="P/E"
                  active={sort.key === "pe"}
                  dir={sort.dir}
                  onClick={() => onSort("pe")}
                  align="right"
                />
              </tr>
            </thead>
            <tbody>
              {shown.map((r) => (
                <ScreenerRowView
                  key={r.t}
                  r={r}
                  watched={watchedSet.has(r.t)}
                  toggleWatchlist={toggleWatchlist}
                />
              ))}
              {shown.length === 0 && (
                <tr>
                  <td
                    colSpan={7}
                    className="px-4 py-10 text-center text-[12px] text-muted-foreground"
                  >
                    No names match these filters.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </section>
    </AppShell>
  );
}

/**
 * `filtered`/`shown` are rebuilt on every quote tick (§ universe-table.tsx carries the same
 * note in full), so a plain inline row re-renders all `MAX_ROWS` names on every tick regardless
 * of which symbol actually moved. Memoize on the fields that actually change tick-to-tick.
 */
const ScreenerRowView = memo(
  function ScreenerRowView({
    r,
    watched,
    toggleWatchlist,
  }: {
    r: ScreenerRow;
    watched: boolean;
    toggleWatchlist: (symbol: string) => void;
  }) {
    const up = r.chg >= 0;
    return (
      <tr className="hairline-t transition hover:bg-surface">
        <td className="px-2 py-2.5 text-center">
          <WatchStarButton watched={watched} onToggle={() => toggleWatchlist(r.t)} />
        </td>
        <td className="px-4 py-2.5">
          <div className="flex items-center gap-2">
            <TickerLink symbol={r.t} />
            <span className="max-w-[220px] truncate text-[11px] text-muted-foreground">{r.n}</span>
          </div>
        </td>
        <td className="px-4 py-2.5">
          <SectorLabel sector={r.s} />
        </td>
        <td className="mono px-4 py-2.5 text-right text-[12.5px]">{fmtNum(r.price)}</td>
        <td className={`mono px-4 py-2.5 text-right text-[12px] ${up ? "text-up" : "text-down"}`}>
          {up ? "+" : ""}
          {fmtNum(r.chg)}%
        </td>
        <td className="mono px-4 py-2.5 text-right text-[12px] text-muted-foreground">
          {r.mc != null ? `$${fmtCompact(r.mc * 1e9)}` : "—"}
        </td>
        <td className="mono px-4 py-2.5 text-right text-[12px] text-muted-foreground">
          {r.pe != null && r.pe > 0 ? fmtNum(r.pe, 1) : "—"}
        </td>
      </tr>
    );
  },
  (prev, next) =>
    prev.watched === next.watched &&
    prev.r.t === next.r.t &&
    prev.r.price === next.r.price &&
    prev.r.chg === next.r.chg &&
    prev.r.mc === next.r.mc &&
    prev.r.pe === next.r.pe,
);
