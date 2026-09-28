import { memo, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "@tanstack/react-router";
import { useVirtualizer } from "@tanstack/react-virtual";
import { Star } from "lucide-react";
import { useUniverse } from "@/hooks/use-universe";
import { useQuoteStream } from "@/hooks/use-quote-stream";
import { useFlash } from "@/hooks/use-flash";
import { useWatchlist } from "@/hooks/use-watchlist";
import { useProfile } from "@/hooks/use-profile";
import { fmtNum, fmtPct } from "@/lib/format";
import type { UniverseItem } from "@/lib/repositories/types";
import { PanelLoading, PanelError } from "@/components/panel-state";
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

type SortKey = "r" | "t" | "p" | "chg" | "mc" | "pe" | "div" | "beta";

function mergedRow(row: UniverseItem, live: { price: number; chg: number } | undefined) {
  return live ? { ...row, p: live.price, chg: live.chg } : row;
}

export function UniverseTable() {
  const { data, isLoading, isError, error, refetch } = useUniverse();
  const quotes = useQuoteStream();
  const { symbols: watched, toggle: toggleWatchlist } = useWatchlist();
  const watchedSet = useMemo(() => new Set(watched), [watched]);

  const [query, setQuery] = useState("");
  const [sector, setSector] = useState("All");
  const [watchOnly, setWatchOnly] = useState(false);
  // Screener-style filters, added alongside the existing ones -- OVERVIEW's own default stays
  // "All" for every one of them, unlike SCREENER's narrower default, because this page's whole
  // job is "show everything, let me sort and watch," not "start from a candidate shortlist."
  const [cap, setCap] = useState<CapBandKey>("All");
  const [move, setMove] = useState<MoveKey>("All");
  const [pe, setPe] = useState<PeKey>("All");
  const [sort, setSort] = useState<{ key: SortKey; dir: SortDir }>({ key: "r", dir: "asc" });

  const sectors = useMemo(() => {
    if (!data) return [];
    return [...new Set(data.map((r) => r.s))].sort();
  }, [data]);

  // A sector from the profile is applied ONCE, as a starting point, and only while the filter is
  // still untouched -- ported from the former Screener tab when its filters merged in here. A
  // pre-applied filter genuinely removes rows from view, so it has to be visible and escapable:
  // the select shows the value, and the subtitle below says where it came from.
  const { data: profile } = useProfile();
  const profileSector = profile?.defaults?.universe?.sector;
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

  const rows = useMemo(() => {
    if (!data) return [];
    let out = data.map((r) => mergedRow(r, quotes[r.t]));
    if (sector !== "All") out = out.filter((r) => r.s === sector);
    if (watchOnly) out = out.filter((r) => watchedSet.has(r.t));
    out = out.filter(
      (r) => CAP_BANDS[cap](r.mc) && MOVE_FILTERS[move](r.chg) && PE_FILTERS[pe](r.pe),
    );
    if (query.trim()) {
      const q = query.trim().toUpperCase();
      out = out.filter((r) => r.t.includes(q) || r.n.toUpperCase().includes(q));
    }
    const dir = sort.dir === "asc" ? 1 : -1;
    out = [...out].sort((a, b) => {
      const av = a[sort.key];
      const bv = b[sort.key];
      if (typeof av === "string" && typeof bv === "string") return av.localeCompare(bv) * dir;
      const an = av == null ? -Infinity : Number(av);
      const bn = bv == null ? -Infinity : Number(bv);
      return (an - bn) * dir;
    });
    return out;
  }, [data, quotes, sector, watchOnly, watchedSet, cap, move, pe, query, sort]);

  const onSort = (key: SortKey) => setSort((s) => toggleSort(s, key, "asc"));

  // Virtualized rows -- at full-universe scale (5,500+) an unvirtualized <tbody> put 60k+ DOM
  // nodes on the page, which is a mount/scroll cost the UniverseRow memo comparator above
  // doesn't touch (that guards per-tick RE-render cost, not initial mount cost). 32px is a
  // starting estimate only; `measureElement` below corrects it to each row's real rendered
  // height, so a density change (--density-row-py) or a font-size tweak never needs a matching
  // estimate update here.
  const scrollRef = useRef<HTMLDivElement>(null);
  const rowVirtualizer = useVirtualizer({
    count: rows.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => 32,
    overscan: 12,
  });
  const virtualItems = rowVirtualizer.getVirtualItems();
  const paddingTop = virtualItems.length > 0 ? virtualItems[0].start : 0;
  const paddingBottom =
    virtualItems.length > 0
      ? rowVirtualizer.getTotalSize() - virtualItems[virtualItems.length - 1].end
      : 0;

  if (isLoading) {
    return (
      <section className="rounded-lg border border-hairline bg-card shadow-panel">
        <PanelLoading label="Loading universe…" rows={10} />
      </section>
    );
  }
  if (isError) {
    return (
      <section className="rounded-lg border border-hairline bg-card shadow-panel">
        <PanelError error={error} onRetry={() => refetch()} />
      </section>
    );
  }

  return (
    <section className="rounded-lg border border-hairline bg-card shadow-panel">
      <div className="hairline-b panel-gap panel-header-py flex flex-wrap items-end justify-between px-4">
        <div>
          {/* Tracks the CAP BAND only, which is what CAP_BAND_TITLES exists for and what the
              original SCREENER bug was about. Deliberately does not try to describe the sector,
              move and P/E filters too: a heading composed from four filters is one that will
              eventually misdescribe one of them, and that is the failure this is fixing rather
              than a nicer version of it. Unfiltered shows the tab's own name. */}
          <h2 className="text-[13px] font-semibold text-foreground">
            {cap === "All" ? "Overview" : CAP_BAND_TITLES[cap]}
          </h2>
          <p className="text-[10.5px] text-muted-foreground">
            {rows.length} of {data?.length ?? 0} companies
            {fromProfile && sector !== "All" ? ` · ${sector} from your profile` : ""}
          </p>
        </div>
        <div className="flex flex-wrap items-end gap-2">
          <button
            onClick={() => setWatchOnly((v) => !v)}
            className={`flex h-9 items-center gap-1 rounded-md border px-2.5 text-[10.5px] font-medium tracking-wide uppercase transition ${
              watchOnly
                ? "border-primary/60 bg-primary/10 text-primary"
                : "border-hairline text-muted-foreground hover:text-foreground"
            }`}
          >
            <Star className="h-3 w-3" /> Watchlist
          </button>
          <LabeledSelect
            label="Sector"
            value={sector}
            onChange={setSector}
            options={["All", ...sectors]}
          />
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
          <SearchBox value={query} onChange={setQuery} placeholder="Filter…" />
        </div>
      </div>

      <div ref={scrollRef} className="max-h-[70vh] overflow-auto sm:max-h-[720px]">
        <table className="w-full border-collapse">
          <caption className="sr-only">
            Universe of tracked symbols with live price and change
          </caption>
          <thead className="sticky top-0 z-10 bg-surface text-[10px] font-medium tracking-wider text-muted-foreground uppercase">
            <tr className="hairline-b">
              <th scope="col" className="w-8 px-2 py-1.5" />
              <SortableTh
                label="#"
                onClick={() => onSort("r")}
                active={sort.key === "r"}
                dir={sort.dir}
                align="left"
              />
              <SortableTh
                label="Sym"
                onClick={() => onSort("t")}
                active={sort.key === "t"}
                dir={sort.dir}
                align="left"
              />
              <th scope="col" className="px-3 py-1.5 text-left font-medium">
                Name
              </th>
              <th scope="col" className="px-3 py-1.5 text-left font-medium">
                Sector
              </th>
              <SortableTh
                label="Last"
                onClick={() => onSort("p")}
                active={sort.key === "p"}
                dir={sort.dir}
                align="right"
              />
              <SortableTh
                label="Chg %"
                onClick={() => onSort("chg")}
                active={sort.key === "chg"}
                dir={sort.dir}
                align="right"
              />
              <SortableTh
                label="MCap"
                onClick={() => onSort("mc")}
                active={sort.key === "mc"}
                dir={sort.dir}
                align="right"
              />
              <SortableTh
                label="P/E"
                onClick={() => onSort("pe")}
                active={sort.key === "pe"}
                dir={sort.dir}
                align="right"
              />
              <SortableTh
                label="Div"
                onClick={() => onSort("div")}
                active={sort.key === "div"}
                dir={sort.dir}
                align="right"
              />
              <th scope="col" className="px-3 py-1.5 text-right font-medium">
                52W Range
              </th>
              <SortableTh
                label="β"
                onClick={() => onSort("beta")}
                active={sort.key === "beta"}
                dir={sort.dir}
                align="right"
              />
            </tr>
          </thead>
          <tbody>
            {paddingTop > 0 && (
              <tr aria-hidden="true">
                <td colSpan={12} style={{ height: paddingTop, padding: 0, border: 0 }} />
              </tr>
            )}
            {virtualItems.map((vi) => {
              const row = rows[vi.index];
              return (
                <UniverseRow
                  key={row.t}
                  row={row}
                  watched={watchedSet.has(row.t)}
                  toggleWatchlist={toggleWatchlist}
                  dataIndex={vi.index}
                  measureRef={rowVirtualizer.measureElement}
                />
              );
            })}
            {paddingBottom > 0 && (
              <tr aria-hidden="true">
                <td colSpan={12} style={{ height: paddingBottom, padding: 0, border: 0 }} />
              </tr>
            )}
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
    prev.dataIndex === next.dataIndex &&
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
  dataIndex,
  measureRef,
}: {
  row: UniverseItem;
  watched: boolean;
  toggleWatchlist: (symbol: string) => void;
  dataIndex: number;
  measureRef: (node: Element | null) => void;
}) {
  const navigate = useNavigate();
  const priceFlash = useFlash(row.p ?? undefined);
  const up = (row.chg ?? 0) >= 0;

  return (
    <tr
      ref={measureRef}
      data-index={dataIndex}
      onClick={() => navigate({ to: "/company/$symbol", params: { symbol: row.t } })}
      className="hairline-t cursor-pointer transition hover:bg-surface"
    >
      <td className="row-py px-2 text-center">
        <WatchStarButton watched={watched} onToggle={() => toggleWatchlist(row.t)} />
      </td>
      <td className="row-py mono px-3 text-[11px] text-muted-foreground">{row.r}</td>
      <td className="row-py px-3">
        <TickerLink symbol={row.t} />
      </td>
      <td className="row-py max-w-[180px] truncate px-3 text-[11.5px] text-muted-foreground">
        {row.n}
      </td>
      <td className="row-py px-3">
        <SectorLabel sector={row.s} />
      </td>
      <td className={`row-py mono px-3 text-right text-[12px] text-foreground ${priceFlash}`}>
        {row.p != null ? fmtNum(row.p) : "—"}
      </td>
      <td className={`row-py mono px-3 text-right text-[11.5px] ${up ? "text-up" : "text-down"}`}>
        {row.chg != null ? fmtPct(row.chg) : "—"}
      </td>
      <td className="row-py mono px-3 text-right text-[11.5px] text-muted-foreground">
        {row.mc != null ? `$${fmtNum(row.mc, 1)}B` : "—"}
      </td>
      <td className="row-py mono px-3 text-right text-[11.5px] text-muted-foreground">
        {row.pe != null ? fmtNum(row.pe, 1) : "—"}
      </td>
      <td className="row-py mono px-3 text-right text-[11.5px] text-muted-foreground">
        {row.div != null ? fmtNum(row.div, 2) : "—"}
      </td>
      <td className="row-py mono px-3 text-right text-[10.5px] text-muted-foreground">
        {row.lo52 != null && row.hi52 != null
          ? `${fmtNum(row.lo52, 0)}–${fmtNum(row.hi52, 0)}`
          : "—"}
      </td>
      <td className="row-py mono px-3 text-right text-[11.5px] text-muted-foreground">
        {row.beta != null ? fmtNum(row.beta, 2) : "—"}
      </td>
    </tr>
  );
}
