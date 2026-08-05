import { createFileRoute, Link } from "@tanstack/react-router";
import { memo, useEffect, useMemo, useRef, useState } from "react";
import { AppShell } from "@/components/app-shell";
import { useUniverse } from "@/hooks/use-universe";
import { useProfile } from "@/hooks/use-profile";
import { useQuoteStream } from "@/hooks/use-quote-stream";
import { fmtCompact, fmtNum } from "@/lib/format";
import type { UniverseItem } from "@/lib/repositories/types";
import { Filter, Search, ArrowDown, ArrowUp, ArrowUpDown } from "lucide-react";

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
 * Market cap (`mc`) arrives in billions of dollars (AAPL ~= 4709.6).
 */

// Every band but "All" requires a known cap: an unknown market cap is not "small", and
// coalescing it to 0 wrongly dropped names like KR into the <$2B band.
const CAP_BANDS = {
  All: () => true,
  "Mega · >$200B": (mc: number | null) => mc != null && mc > 200,
  "Large · $10–200B": (mc: number | null) => mc != null && mc >= 10 && mc <= 200,
  "Small & Mid · <$10B": (mc: number | null) => mc != null && mc < 10,
  "Mid · $2–10B": (mc: number | null) => mc != null && mc >= 2 && mc < 10,
  "Small · <$2B": (mc: number | null) => mc != null && mc < 2,
} as const;

const MOVE_FILTERS = {
  All: () => true,
  Gainers: (chg: number) => chg > 0,
  Losers: (chg: number) => chg < 0,
  "Big movers · ±3%": (chg: number) => Math.abs(chg) >= 3,
} as const;

const PE_FILTERS = {
  All: () => true,
  "Profitable (P/E > 0)": (pe: number | null) => pe != null && pe > 0,
  "Value · P/E < 15": (pe: number | null) => pe != null && pe > 0 && pe < 15,
  "P/E 15–30": (pe: number | null) => pe != null && pe >= 15 && pe <= 30,
  "Growth · P/E > 30": (pe: number | null) => pe != null && pe > 30,
} as const;

type SortKey = "t" | "p" | "chg" | "mc" | "pe";

/** How each sortable column reads a value; nulls sort last regardless of direction. */
const SORT_VALUE: Record<SortKey, (r: ScreenerRow) => number | string | null> = {
  t: (r) => r.t,
  p: (r) => r.price,
  chg: (r) => r.chg,
  mc: (r) => r.mc,
  pe: (r) => r.pe,
};

type ScreenerRow = UniverseItem & { price: number; chg: number };

const MAX_ROWS = 400;
const DEFAULT_CAP: keyof typeof CAP_BANDS = "Small & Mid · <$10B";

function ScreenerPage() {
  const { data: universe } = useUniverse();
  const quotes = useQuoteStream();

  const [q, setQ] = useState("");
  const [sector, setSector] = useState("All");
  const [cap, setCap] = useState<keyof typeof CAP_BANDS>(DEFAULT_CAP);
  const [move, setMove] = useState<keyof typeof MOVE_FILTERS>("All");
  const [pe, setPe] = useState<keyof typeof PE_FILTERS>("All");
  const [sort, setSort] = useState<{ key: SortKey; dir: "asc" | "desc" }>({
    key: "mc",
    dir: "desc",
  });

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

    const read = SORT_VALUE[sort.key];
    rows.sort((a, b) => {
      const av = read(a);
      const bv = read(b);
      if (av == null && bv == null) return 0;
      if (av == null) return 1; // nulls always last
      if (bv == null) return -1;
      if (typeof av === "string" || typeof bv === "string") {
        const cmp = String(av).localeCompare(String(bv));
        return sort.dir === "asc" ? cmp : -cmp;
      }
      return sort.dir === "asc" ? av - bv : bv - av;
    });
    return rows;
  }, [priced, q, sector, cap, move, pe, sort]);

  const shown = filtered.slice(0, MAX_ROWS);

  const toggleSort = (key: SortKey) =>
    setSort((s) =>
      s.key === key
        ? { key, dir: s.dir === "asc" ? "desc" : "asc" }
        : { key, dir: key === "t" ? "asc" : "desc" },
    );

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
          <h1 className="mt-1 text-2xl font-semibold tracking-tight">
            Small &amp; Mid Cap Companies
          </h1>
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

      <div className="mb-3 flex flex-wrap gap-2">
        <div className="flex h-9 items-center gap-2 rounded-md border border-hairline bg-card px-3">
          <Search className="h-3.5 w-3.5 text-muted-foreground" />
          <input
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="Symbol or name"
            className="w-44 bg-transparent text-[12.5px] outline-none placeholder:text-muted-foreground/70"
          />
        </div>
        <SelectFilter icon value={sector} onChange={setSector} options={sectors} />
        <SelectFilter
          value={cap}
          onChange={(v) => setCap(v as keyof typeof CAP_BANDS)}
          options={Object.keys(CAP_BANDS)}
        />
        <SelectFilter
          value={move}
          onChange={(v) => setMove(v as keyof typeof MOVE_FILTERS)}
          options={Object.keys(MOVE_FILTERS)}
        />
        <SelectFilter
          value={pe}
          onChange={(v) => setPe(v as keyof typeof PE_FILTERS)}
          options={Object.keys(PE_FILTERS)}
        />
      </div>

      <section className="overflow-hidden rounded-lg border border-hairline bg-card">
        <div className="overflow-x-auto">
          <table className="w-full">
            <caption className="sr-only">Screener results</caption>
            <thead className="bg-surface/60 text-[10px] font-medium tracking-wider text-muted-foreground uppercase">
              <tr className="hairline-b">
                <SortHeader label="Symbol" col="t" sort={sort} onClick={toggleSort} align="left" />
                <th scope="col" className="px-4 py-2 text-left font-medium">
                  Sector
                </th>
                <SortHeader label="Price" col="p" sort={sort} onClick={toggleSort} align="right" />
                <SortHeader
                  label="Chg %"
                  col="chg"
                  sort={sort}
                  onClick={toggleSort}
                  align="right"
                />
                <SortHeader
                  label="Mkt Cap"
                  col="mc"
                  sort={sort}
                  onClick={toggleSort}
                  align="right"
                />
                <SortHeader label="P/E" col="pe" sort={sort} onClick={toggleSort} align="right" />
              </tr>
            </thead>
            <tbody>
              {shown.map((r) => (
                <ScreenerRowView key={r.t} r={r} />
              ))}
              {shown.length === 0 && (
                <tr>
                  <td
                    colSpan={6}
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
  function ScreenerRowView({ r }: { r: ScreenerRow }) {
    const up = r.chg >= 0;
    return (
      <tr className="hairline-t transition hover:bg-surface">
        <td className="px-4 py-2.5">
          <Link to="/company/$symbol" params={{ symbol: r.t }} className="flex items-center gap-2">
            <span className="mono text-[12.5px] font-semibold text-foreground">{r.t}</span>
            <span className="max-w-[220px] truncate text-[11px] text-muted-foreground">{r.n}</span>
          </Link>
        </td>
        <td className="px-4 py-2.5 text-[11px] text-muted-foreground">{r.s}</td>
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
    prev.r.t === next.r.t &&
    prev.r.price === next.r.price &&
    prev.r.chg === next.r.chg &&
    prev.r.mc === next.r.mc &&
    prev.r.pe === next.r.pe,
);

function SelectFilter({
  value,
  onChange,
  options,
  icon,
}: {
  value: string;
  onChange: (v: string) => void;
  options: string[];
  icon?: boolean;
}) {
  return (
    <div className="flex h-9 items-center gap-2 rounded-md border border-hairline bg-card px-3">
      {icon && <Filter className="h-3.5 w-3.5 text-muted-foreground" />}
      <select
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className="bg-transparent text-[12.5px] outline-none"
      >
        {options.map((o) => (
          <option key={o}>{o}</option>
        ))}
      </select>
    </div>
  );
}

function SortHeader({
  label,
  col,
  sort,
  onClick,
  align,
}: {
  label: string;
  col: SortKey;
  sort: { key: SortKey; dir: "asc" | "desc" };
  onClick: (c: SortKey) => void;
  align: "left" | "right";
}) {
  const active = sort.key === col;
  const Icon = !active ? ArrowUpDown : sort.dir === "asc" ? ArrowUp : ArrowDown;
  return (
    <th
      scope="col"
      className={`px-4 py-2 font-medium ${align === "right" ? "text-right" : "text-left"}`}
    >
      <button
        onClick={() => onClick(col)}
        className={`inline-flex items-center gap-1 uppercase ${align === "right" ? "flex-row-reverse" : ""} ${active ? "text-foreground" : "hover:text-foreground"}`}
      >
        {label}
        <Icon className="h-3 w-3" />
      </button>
    </th>
  );
}
