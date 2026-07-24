/**
 * One sector dropdown, shared by every tab that filters the equity universe (Universe,
 * Screener, Earnings, Heatmap). Options are always derived from the live universe rows by
 * the caller, so the list is whatever GICS-11 sectors the backend actually tags -- there is
 * no hardcoded sector list to drift out of sync with `server/config.py`.
 */
export function SectorFilter({
  value,
  onChange,
  sectors,
}: {
  value: string;
  onChange: (value: string) => void;
  sectors: string[];
}) {
  return (
    <select
      value={value}
      onChange={(e) => onChange(e.target.value)}
      aria-label="Filter by sector"
      className="mono rounded-md border border-hairline bg-background px-2 py-1 text-[11px] outline-none focus:border-primary"
    >
      <option value="All">All sectors</option>
      {sectors.map((s) => (
        <option key={s} value={s}>
          {s}
        </option>
      ))}
    </select>
  );
}

/** Distinct sectors present in the given rows, sorted -- the option list for SectorFilter. */
export function sectorsOf(rows: { s: string }[] | undefined): string[] {
  return Array.from(new Set((rows ?? []).map((r) => r.s))).sort();
}
