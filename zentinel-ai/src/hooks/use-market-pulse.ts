import { useMemo } from "react";
import { useUniverse } from "./use-universe";
import { useQuoteStream } from "./use-quote-stream";
import type { UniverseItem } from "@/lib/repositories/types";

export type MoverRow = { t: string; n: string; chg: number };
export type SectorPerf = { sector: string; avgChg: number };

export function useMarketPulse() {
  const { data } = useUniverse();
  const quotes = useQuoteStream();

  return useMemo(() => {
    if (!data) {
      return {
        gainers: [] as MoverRow[],
        losers: [] as MoverRow[],
        sectors: [] as SectorPerf[],
        earnSoon: [] as UniverseItem[],
        avgChg: 0,
      };
    }

    const merged: MoverRow[] = data.map((r) => ({
      t: r.t,
      n: r.n,
      chg: quotes[r.t]?.chg ?? r.chg ?? 0,
    }));
    const sorted = [...merged].sort((a, b) => b.chg - a.chg);
    const gainers = sorted.slice(0, 5);
    const losers = sorted.slice(-5).reverse();
    const avgChg = merged.reduce((a, r) => a + r.chg, 0) / (merged.length || 1);

    const bySector = new Map<string, { sum: number; n: number }>();
    for (const r of data) {
      const chg = quotes[r.t]?.chg ?? r.chg ?? 0;
      const e = bySector.get(r.s) ?? { sum: 0, n: 0 };
      e.sum += chg;
      e.n += 1;
      bySector.set(r.s, e);
    }
    const sectors = [...bySector.entries()]
      .map(([sector, v]) => ({ sector, avgChg: v.sum / v.n }))
      .sort((a, b) => b.avgChg - a.avgChg);

    const earnSoon = data
      .filter((r) => r.eDate && !r.eDatePast)
      .sort((a, b) => (a.eDate ?? "").localeCompare(b.eDate ?? ""))
      .slice(0, 5);

    return { gainers, losers, sectors, earnSoon, avgChg };
  }, [data, quotes]);
}
