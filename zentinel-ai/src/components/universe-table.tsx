import { memo, useMemo, useState } from "react";
import { Link, useNavigate } from "@tanstack/react-router";
import { Star, Search } from "lucide-react";
import { useUniverse } from "@/hooks/use-universe";
import { useQuoteStream } from "@/hooks/use-quote-stream";
import { useFlash } from "@/hooks/use-flash";
import { useWatchlist } from "@/hooks/use-watchlist";
import { fmtNum, fmtPct } from "@/lib/format";
import type { UniverseItem } from "@/lib/repositories/types";
import { PanelLoading, PanelError } from "@/components/panel-state";

type SortKey = "r" | "t" | "p" | "chg" | "mc" | "pe" | "div" | "beta";
type SortDir = "asc" | "desc";

function mergedRow(row: UniverseItem, live: { price: number; chg: number } | undefined) {
  return live ? { ...row, p: live.price, chg: live.chg } : row;
}

export function UniverseTable() {
  const { data, isLoading, isError, error, refetch } = useUniverse();
  const quotes = useQuoteStream();
  const { symbols: watched, toggle: toggleWatchlist } = useWatchlist();
  const watchedSet = useMemo(() => new Set(watched), [watched]);

  const [query, setQuery] = useState("");
  const [sector, setSector] = useState("ALL");
  const [watchOnly, setWatchOnly] = useState(false);
  const [sortKey, setSortKey] = useState<SortKey>("r");
  const [sortDir, setSortDir] = useState<SortDir>("asc");

  const sectors = useMemo(() => {
    if (!data) return [];
    return [...new Set(data.map((r) => r.s))].sort();
  }, [data]);

  const rows = useMemo(() => {
    if (!data) return [];
    let out = data.map((r) => mergedRow(r, quotes[r.t]));
    if (sector !== "ALL") out = out.filter((r) => r.s === sector);
    if (watchOnly) out = out.filter((r) => watchedSet.has(r.t));
    if (query.trim()) {
      const q = query.trim().toUpperCase();
      out = out.filter((r) => r.t.includes(q) || r.n.toUpperCase().includes(q));
    }
    const dir = sortDir === "asc" ? 1 : -1;
    out = [...out].sort((a, b) => {
      const av = a[sortKey];
      const bv = b[sortKey];
      if (typeof av === "string" && typeof bv === "string") return av.localeCompare(bv) * dir;
      const an = av == null ? -Infinity : Number(av);
      const bn = bv == null ? -Infinity : Number(bv);
      return (an - bn) * dir;
    });
    return out;
  }, [data, quotes, sector, watchOnly, watchedSet, query, sortKey, sortDir]);

  const toggleSort = (key: SortKey) => {
    if (key === sortKey) setSortDir((d) => (d === "asc" ? "desc" : "asc"));
    else {
      setSortKey(key);
      setSortDir("asc");
    }
  };

  if (isLoading) {
    return (
      <section className="rounded-lg border border-hairline bg-card">
        <PanelLoading label="Loading universe…" rows={10} />
      </section>
    );
  }
  if (isError) {
    return (
      <section className="rounded-lg border border-hairline bg-card">
        <PanelError error={error} onRetry={() => refetch()} />
      </section>
    );
  }

  return (
    <section className="rounded-lg border border-hairline bg-card">
      <div className="hairline-b flex flex-wrap items-center justify-between gap-3 px-4 py-3">
        <div>
          <h2 className="text-[13px] font-semibold text-foreground">Overview</h2>
          <p className="text-[10.5px] text-muted-foreground">
            {rows.length} of {data?.length ?? 0} companies
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button
            onClick={() => setWatchOnly((v) => !v)}
            className={`flex items-center gap-1 rounded-md border px-2 py-1 text-[10.5px] font-medium tracking-wide uppercase transition ${
              watchOnly
                ? "border-primary/60 bg-primary/10 text-primary"
                : "border-hairline text-muted-foreground hover:text-foreground"
            }`}
          >
            <Star className="h-3 w-3" /> Watchlist
          </button>
          <select
            value={sector}
            onChange={(e) => setSector(e.target.value)}
            className="mono rounded-md border border-hairline bg-background px-2 py-1 text-[11px] outline-none focus:border-primary"
          >
            <option value="ALL">All sectors</option>
            {sectors.map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </select>
          <div className="flex items-center gap-1.5 rounded-md border border-hairline bg-background px-2 py-1">
            <Search className="h-3 w-3 text-muted-foreground" />
            <input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Filter…"
              className="w-28 bg-transparent text-[11px] outline-none placeholder:text-muted-foreground/70"
            />
          </div>
        </div>
      </div>

      <div className="max-h-[70vh] overflow-auto sm:max-h-[720px]">
        <table className="w-full border-collapse">
          <caption className="sr-only">
            Universe of tracked symbols with live price and change
          </caption>
          <thead className="sticky top-0 z-10 bg-surface text-[10px] font-medium tracking-wider text-muted-foreground uppercase">
            <tr className="hairline-b">
              <th scope="col" className="w-8 px-2 py-1.5" />
              <Th
                label="#"
                onClick={() => toggleSort("r")}
                active={sortKey === "r"}
                dir={sortDir}
                align="left"
              />
              <Th
                label="Sym"
                onClick={() => toggleSort("t")}
                active={sortKey === "t"}
                dir={sortDir}
                align="left"
              />
              <th scope="col" className="px-3 py-1.5 text-left font-medium">
                Name
              </th>
              <th scope="col" className="px-3 py-1.5 text-left font-medium">
                Sector
              </th>
              <Th
                label="Last"
                onClick={() => toggleSort("p")}
                active={sortKey === "p"}
                dir={sortDir}
                align="right"
              />
              <Th
                label="Chg %"
                onClick={() => toggleSort("chg")}
                active={sortKey === "chg"}
                dir={sortDir}
                align="right"
              />
              <Th
                label="MCap"
                onClick={() => toggleSort("mc")}
                active={sortKey === "mc"}
                dir={sortDir}
                align="right"
              />
              <Th
                label="P/E"
                onClick={() => toggleSort("pe")}
                active={sortKey === "pe"}
                dir={sortDir}
                align="right"
              />
              <Th
                label="Div"
                onClick={() => toggleSort("div")}
                active={sortKey === "div"}
                dir={sortDir}
                align="right"
              />
              <th scope="col" className="px-3 py-1.5 text-right font-medium">
                52W Range
              </th>
              <Th
                label="β"
                onClick={() => toggleSort("beta")}
                active={sortKey === "beta"}
                dir={sortDir}
                align="right"
              />
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <UniverseRow
                key={row.t}
                row={row}
                watched={watchedSet.has(row.t)}
                toggleWatchlist={toggleWatchlist}
              />
            ))}
            {rows.length === 0 && (
              <tr>
                <td
                  colSpan={12}
                  className="px-4 py-8 text-center text-[12px] text-muted-foreground"
                >
                  No symbols match.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function Th({
  label,
  onClick,
  active,
  dir,
  align,
}: {
  label: string;
  onClick: () => void;
  active: boolean;
  dir: SortDir;
  align: "left" | "right";
}) {
  return (
    <th
      scope="col"
      onClick={onClick}
      className={`cursor-pointer select-none px-3 py-1.5 font-medium hover:text-foreground ${align === "right" ? "text-right" : "text-left"}`}
    >
      {label}
      {active && <span className="ml-0.5">{dir === "asc" ? "▲" : "▼"}</span>}
    </th>
  );
}

/**
 * `rows` in the parent is rebuilt on every quote tick (a new WebSocket snapshot means a new
 * `quotes` object, which invalidates the `useMemo` for the whole 1500+ row list), so every row
 * gets a brand-new object identity every tick regardless of whether ITS symbol actually moved.
 * Plain memo would see a changed `row` reference and re-render all ~1,500 rows anyway --
 * exactly the per-tick full-table reconciliation that made switching tabs feel stuck while the
 * feed was live. Compare the fields that actually change tick-to-tick instead of the reference.
 */
const UniverseRow = memo(UniverseRowImpl, (prev, next) => {
  return (
    prev.watched === next.watched &&
    prev.row.t === next.row.t &&
    prev.row.p === next.row.p &&
    prev.row.chg === next.row.chg &&
    prev.row.mc === next.row.mc &&
    prev.row.pe === next.row.pe &&
    prev.row.div === next.row.div &&
    prev.row.lo52 === next.row.lo52 &&
    prev.row.hi52 === next.row.hi52 &&
    prev.row.beta === next.row.beta
  );
});

function UniverseRowImpl({
  row,
  watched,
  toggleWatchlist,
}: {
  row: UniverseItem;
  watched: boolean;
  toggleWatchlist: (symbol: string) => void;
}) {
  const navigate = useNavigate();
  const priceFlash = useFlash(row.p ?? undefined);
  const up = (row.chg ?? 0) >= 0;

  return (
    <tr
      onClick={() => navigate({ to: "/company/$symbol", params: { symbol: row.t } })}
      className="hairline-t cursor-pointer transition hover:bg-surface"
    >
      <td className="px-2 py-1 text-center">
        <button
          onClick={(e) => {
            e.stopPropagation();
            toggleWatchlist(row.t);
          }}
          aria-label={watched ? "Remove from watchlist" : "Add to watchlist"}
          className={
            watched ? "text-primary" : "text-muted-foreground/40 hover:text-muted-foreground"
          }
        >
          <Star className="h-3 w-3" fill={watched ? "currentColor" : "none"} />
        </button>
      </td>
      <td className="mono px-3 py-1 text-[11px] text-muted-foreground">{row.r}</td>
      <td className="px-3 py-1">
        {/* Kept as a real Link, not just relying on the row's onClick -- this is what lets a
            row still be reachable by keyboard Tab, and still support middle-click/ctrl-click
            to open in a new tab, neither of which a div-level onClick alone provides. */}
        <Link
          to="/company/$symbol"
          params={{ symbol: row.t }}
          onClick={(e) => e.stopPropagation()}
          className="mono text-[12px] font-semibold text-foreground hover:text-primary"
        >
          {row.t}
        </Link>
      </td>
      <td className="max-w-[180px] truncate px-3 py-1 text-[11.5px] text-muted-foreground">
        {row.n}
      </td>
      <td className="px-3 py-1">
        <span className="mono rounded border border-hairline px-1.5 py-0.5 text-[9.5px] tracking-wider text-muted-foreground uppercase">
          {row.s}
        </span>
      </td>
      <td className={`mono px-3 py-1 text-right text-[12px] text-foreground ${priceFlash}`}>
        {row.p != null ? fmtNum(row.p) : "—"}
      </td>
      <td className={`mono px-3 py-1 text-right text-[11.5px] ${up ? "text-up" : "text-down"}`}>
        {row.chg != null ? fmtPct(row.chg) : "—"}
      </td>
      <td className="mono px-3 py-1 text-right text-[11.5px] text-muted-foreground">
        {row.mc != null ? `$${fmtNum(row.mc, 1)}B` : "—"}
      </td>
      <td className="mono px-3 py-1 text-right text-[11.5px] text-muted-foreground">
        {row.pe != null ? fmtNum(row.pe, 1) : "—"}
      </td>
      <td className="mono px-3 py-1 text-right text-[11.5px] text-muted-foreground">
        {row.div != null ? fmtNum(row.div, 2) : "—"}
      </td>
      <td className="mono px-3 py-1 text-right text-[10.5px] text-muted-foreground">
        {row.lo52 != null && row.hi52 != null
          ? `${fmtNum(row.lo52, 0)}–${fmtNum(row.hi52, 0)}`
          : "—"}
      </td>
      <td className="mono px-3 py-1 text-right text-[11.5px] text-muted-foreground">
        {row.beta != null ? fmtNum(row.beta, 2) : "—"}
      </td>
    </tr>
  );
}
