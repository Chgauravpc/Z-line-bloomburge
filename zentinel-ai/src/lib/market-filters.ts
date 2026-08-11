/**
 * Filter definitions for the OVERVIEW table (universe-table.tsx).
 *
 * Extracted while OVERVIEW and the since-removed SCREENER tab still both existed and both
 * rendered the same universe, each with its own copy of these bands and its own page-title
 * logic -- which is how SCREENER's heading came to be hardcoded to "Small & Mid Cap Companies"
 * regardless of the cap band actually selected: a stale label masquerading as live state. The
 * history is kept because it is the reason for the shape of this file: a cap band's filter AND
 * its title are defined together in one table, so they cannot drift apart again. That still
 * matters now that OVERVIEW is the only caller.
 *
 * Market cap (`mc`) arrives in billions of dollars (AAPL ~= 4709.6).
 */

export type CapBandKey =
  | "All"
  | "Mega · >$200B"
  | "Large · $10–200B"
  | "Small & Mid · <$10B"
  | "Mid · $2–10B"
  | "Small · <$2B";

// Every band but "All" requires a known cap: an unknown market cap is not "small", and
// coalescing it to 0 wrongly dropped names like KR into the <$2B band.
export const CAP_BANDS: Record<CapBandKey, (mc: number | null) => boolean> = {
  All: () => true,
  "Mega · >$200B": (mc) => mc != null && mc > 200,
  "Large · $10–200B": (mc) => mc != null && mc >= 10 && mc <= 200,
  "Small & Mid · <$10B": (mc) => mc != null && mc < 10,
  "Mid · $2–10B": (mc) => mc != null && mc >= 2 && mc < 10,
  "Small · <$2B": (mc) => mc != null && mc < 2,
};

/**
 * What to call the table when this band is the active filter. Keeps the title honest -- see the
 * module docstring for the bug that makes this table exist.
 *
 * `"All"` is deliberately absent, and the type says so rather than leaving an entry nothing uses.
 * A heading reading "All Companies" while a sector or P/E filter is narrowing the rows would be
 * the same stale-label failure in a new costume, so the unfiltered case shows the tab's own name
 * instead (`universe-table.tsx`). Every remaining entry states something true of every row on
 * screen, even when another filter is also active.
 */
export const CAP_BAND_TITLES: Record<Exclude<CapBandKey, "All">, string> = {
  "Mega · >$200B": "Mega Cap Companies",
  "Large · $10–200B": "Large Cap Companies",
  "Small & Mid · <$10B": "Small & Mid Cap Companies",
  "Mid · $2–10B": "Mid Cap Companies",
  "Small · <$2B": "Small Cap Companies",
};

export type MoveKey = "All" | "Gainers" | "Losers" | "Big movers · ±3%";

export const MOVE_FILTERS: Record<MoveKey, (chg: number | null) => boolean> = {
  All: () => true,
  Gainers: (chg) => (chg ?? 0) > 0,
  Losers: (chg) => (chg ?? 0) < 0,
  "Big movers · ±3%": (chg) => Math.abs(chg ?? 0) >= 3,
};

export type PeKey =
  "All" | "Profitable (P/E > 0)" | "Value · P/E < 15" | "P/E 15–30" | "Growth · P/E > 30";

export const PE_FILTERS: Record<PeKey, (pe: number | null) => boolean> = {
  All: () => true,
  "Profitable (P/E > 0)": (pe) => pe != null && pe > 0,
  "Value · P/E < 15": (pe) => pe != null && pe > 0 && pe < 15,
  "P/E 15–30": (pe) => pe != null && pe >= 15 && pe <= 30,
  "Growth · P/E > 30": (pe) => pe != null && pe > 30,
};

export type SortDir = "asc" | "desc";

/** The click-to-sort behaviour both tables share: clicking the active column flips direction,
 * clicking a new one adopts its own default direction (each caller decides that default --
 * OVERVIEW's numeric columns and SCREENER's symbol column disagree on it, so this takes the
 * default rather than assuming one). */
export function toggleSort<K extends string>(
  current: { key: K; dir: SortDir },
  key: K,
  defaultDir: SortDir,
): { key: K; dir: SortDir } {
  if (current.key === key) return { key, dir: current.dir === "asc" ? "desc" : "asc" };
  return { key, dir: defaultDir };
}
