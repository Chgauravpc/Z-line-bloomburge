import { useState } from "react";
import { Link } from "@tanstack/react-router";
import { useMarketPulse } from "@/hooks/use-market-pulse";
import { useAlerts } from "@/hooks/use-news";
import { useWatchlist } from "@/hooks/use-watchlist";
import { useUniverse } from "@/hooks/use-universe";
import { useQuoteStream } from "@/hooks/use-quote-stream";
import { fmtNum, fmtPct } from "@/lib/format";
import { Sheet, SheetContent, SheetTitle } from "@/components/ui/sheet";
import { mobileSidebarState, useMobileSidebarOpen } from "@/lib/mobile-sidebar-state";

export function TerminalSidebar() {
  return (
    <>
      <aside
        className="hairline-l hidden w-[224px] shrink-0 flex-col overflow-y-auto bg-surface/40 py-3 xl:flex"
        style={{ borderLeft: "1px solid var(--color-hairline)" }}
      >
        <TerminalSidebarContent />
      </aside>
      <MobileSidebar />
    </>
  );
}

function MobileSidebar() {
  const open = useMobileSidebarOpen();
  return (
    <Sheet open={open} onOpenChange={(v) => mobileSidebarState.set(v)}>
      <SheetContent side="right" className="w-[280px] overflow-y-auto p-0 pt-3 sm:max-w-[280px]">
        <SheetTitle className="sr-only">Market panels</SheetTitle>
        <TerminalSidebarContent />
      </SheetContent>
    </Sheet>
  );
}

function TerminalSidebarContent() {
  const { gainers, losers, sectors, earnSoon, avgChg } = useMarketPulse();
  const { data: alerts } = useAlerts();
  const { data: universe } = useUniverse();
  const quotes = useQuoteStream();
  const { symbols: watched } = useWatchlist();
  const [moversDir, setMoversDir] = useState<"gainers" | "losers">("gainers");

  const watchlistRows = (universe ?? [])
    .filter((r) => watched.includes(r.t))
    .map((r) => ({ t: r.t, p: quotes[r.t]?.price ?? r.p, chg: quotes[r.t]?.chg ?? r.chg }));

  // I9: repointed at the watchlist -- /api/alerts already returns the profile-thresholded,
  // universe-wide movers list, so this is just a client-side intersection with what the user
  // is actually watching, not a second threshold implementation.
  const watchlistAlerts = (alerts ?? []).filter((a) => watched.includes(a.t));

  const movers = moversDir === "gainers" ? gainers : losers;

  const advancers = (universe ?? []).filter((r) => (quotes[r.t]?.chg ?? r.chg ?? 0) >= 0).length;
  const decliners = (universe ?? []).length - advancers;

  return (
    <>
      <SidebarSection title="Mkt Pulse">
        <div className="space-y-1 px-3 text-[11px]">
          <div className="flex justify-between">
            <span className="text-muted-foreground">Breadth</span>
            <span className="mono">
              <span className="text-up">{advancers}↑</span>{" "}
              <span className="text-down">{decliners}↓</span>
            </span>
          </div>
          <div className="flex justify-between">
            <span className="text-muted-foreground">Avg Chg</span>
            <span className={`mono ${avgChg >= 0 ? "text-up" : "text-down"}`}>
              {fmtPct(avgChg)}
            </span>
          </div>
        </div>
      </SidebarSection>

      <SidebarSection title="Watchlist">
        {watchlistRows.length === 0 ? (
          <EmptyRow>Star a symbol in Overview</EmptyRow>
        ) : (
          watchlistRows.map((r) => (
            <SidebarRow key={r.t} to={r.t}>
              <span className="mono font-semibold text-foreground">{r.t}</span>
              <span className={`mono ${(r.chg ?? 0) >= 0 ? "text-up" : "text-down"}`}>
                {r.chg != null ? fmtPct(r.chg) : "—"}
              </span>
            </SidebarRow>
          ))
        )}
      </SidebarSection>

      <SidebarSection title="Alerts">
        {watched.length === 0 ? (
          <EmptyRow>Star a symbol to get watchlist alerts</EmptyRow>
        ) : watchlistAlerts.length === 0 ? (
          <EmptyRow>No active alerts</EmptyRow>
        ) : (
          watchlistAlerts.slice(0, 6).map((a) => (
            <SidebarRow key={a.t} to={a.t}>
              <span className="mono font-semibold text-foreground">{a.t}</span>
              <span className={`mono ${a.chg >= 0 ? "text-up" : "text-down"}`}>
                {fmtPct(a.chg)}
              </span>
            </SidebarRow>
          ))
        )}
      </SidebarSection>

      <div className="px-1 pb-3 hairline-b mb-3">
        <div className="mb-1.5 flex items-center justify-between px-3">
          <span className="text-[10px] font-semibold tracking-wider text-primary uppercase">
            Movers
          </span>
          <div className="flex gap-0.5">
            <button
              onClick={() => setMoversDir("gainers")}
              className={`mono rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                moversDir === "gainers"
                  ? "bg-up/15 text-up"
                  : "text-muted-foreground hover:bg-surface"
              }`}
              aria-pressed={moversDir === "gainers"}
              title="Top gainers"
            >
              ▲
            </button>
            <button
              onClick={() => setMoversDir("losers")}
              className={`mono rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                moversDir === "losers"
                  ? "bg-down/15 text-down"
                  : "text-muted-foreground hover:bg-surface"
              }`}
              aria-pressed={moversDir === "losers"}
              title="Top losers"
            >
              ▼
            </button>
          </div>
        </div>
        <div className="flex flex-col gap-0.5">
          {movers.map((r) => (
            <SidebarRow key={r.t} to={r.t}>
              <span className="mono font-semibold text-foreground">{r.t}</span>
              <span className={`mono ${moversDir === "gainers" ? "text-up" : "text-down"}`}>
                {fmtPct(r.chg)}
              </span>
            </SidebarRow>
          ))}
        </div>
      </div>

      <SidebarSection title="Earn Soon">
        {earnSoon.length === 0 ? (
          <EmptyRow>Nothing scheduled</EmptyRow>
        ) : (
          earnSoon.map((r) => (
            <SidebarRow key={r.t} to={r.t}>
              <span className="mono font-semibold text-foreground">{r.t}</span>
              <span className="mono text-muted-foreground">{r.eDate}</span>
            </SidebarRow>
          ))
        )}
      </SidebarSection>

      <SidebarSection title="Sector" last>
        <div className="flex flex-col gap-1 px-3">
          {sectors.map((s) => (
            <div key={s.sector} className="flex items-center justify-between gap-2 text-[10.5px]">
              <span className="truncate text-muted-foreground">{s.sector}</span>
              <span className={`mono shrink-0 ${s.avgChg >= 0 ? "text-up" : "text-down"}`}>
                {fmtNum(s.avgChg, 1)}%
              </span>
            </div>
          ))}
        </div>
      </SidebarSection>
    </>
  );
}

function SidebarSection({
  title,
  children,
  last,
}: {
  title: string;
  children: React.ReactNode;
  last?: boolean;
}) {
  return (
    <div className={`px-1 pb-3 ${last ? "" : "hairline-b mb-3"}`}>
      <div className="mb-1.5 px-3 text-[10px] font-semibold tracking-wider text-primary uppercase">
        {title}
      </div>
      <div className="flex flex-col gap-0.5">{children}</div>
    </div>
  );
}

function SidebarRow({ to, children }: { to: string; children: React.ReactNode }) {
  return (
    <Link
      to="/company/$symbol"
      params={{ symbol: to }}
      className="flex items-center justify-between gap-2 rounded px-3 py-0.5 text-[11px] hover:bg-surface"
    >
      {children}
    </Link>
  );
}

function EmptyRow({ children }: { children: React.ReactNode }) {
  return <div className="px-3 text-[10.5px] text-muted-foreground">{children}</div>;
}
