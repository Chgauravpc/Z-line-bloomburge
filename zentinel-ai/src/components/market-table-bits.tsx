import { Link } from "@tanstack/react-router";
import { Star, Search, ArrowDown, ArrowUp, ArrowUpDown } from "lucide-react";
import type { SortDir } from "@/lib/market-filters";

/**
 * Table pieces for the OVERVIEW table (universe-table.tsx).
 *
 * Extracted while the since-removed SCREENER tab still existed: both rendered the same universe
 * and had drifted into two different looks for the same fields (a bordered sector chip on one,
 * plain text on the other) purely because each file grew its own copy. One definition per field
 * is still the right shape now that OVERVIEW absorbed SCREENER -- these are the pieces the
 * merged table is assembled from.
 */

export function SortableTh({
  label,
  active,
  dir,
  align,
  onClick,
}: {
  label: string;
  active: boolean;
  dir: SortDir;
  align: "left" | "right";
  onClick: () => void;
}) {
  const Icon = !active ? ArrowUpDown : dir === "asc" ? ArrowUp : ArrowDown;
  return (
    <th
      scope="col"
      className={`px-3 py-1.5 font-medium ${align === "right" ? "text-right" : "text-left"}`}
    >
      <button
        onClick={onClick}
        className={`inline-flex items-center gap-1 uppercase ${align === "right" ? "flex-row-reverse" : ""} ${active ? "text-foreground" : "hover:text-foreground"}`}
      >
        {label}
        <Icon className="h-3 w-3" />
      </button>
    </th>
  );
}

/** Plain text, not a bordered chip -- the chip was the OVERVIEW-only treatment, dropped here
 * because a table already carrying more columns and more filters (both tables, since sub-plan
 * "add screener-style filters to OVERVIEW") does not need a second source of visual weight on
 * every single row. */
export function SectorLabel({ sector }: { sector: string }) {
  return <span className="text-[11px] text-muted-foreground">{sector}</span>;
}

export function WatchStarButton({ watched, onToggle }: { watched: boolean; onToggle: () => void }) {
  return (
    <button
      onClick={(e) => {
        e.stopPropagation();
        onToggle();
      }}
      aria-label={watched ? "Remove from watchlist" : "Add to watchlist"}
      className={watched ? "text-primary" : "text-muted-foreground/40 hover:text-muted-foreground"}
    >
      <Star className="h-3 w-3" fill={watched ? "currentColor" : "none"} />
    </button>
  );
}

/** The ticker cell every row in both tables opens a company from. Kept as a real Link, not
 * only a row-level onClick, so keyboard Tab and middle-click/ctrl-click still work -- a row's
 * own onClick (added when OVERVIEW became fully clickable) cannot provide either. */
export function TickerLink({ symbol }: { symbol: string }) {
  return (
    <Link
      to="/company/$symbol"
      params={{ symbol }}
      onClick={(e) => e.stopPropagation()}
      className="mono text-[12px] font-semibold text-foreground hover:text-primary"
    >
      {symbol}
    </Link>
  );
}

export function SearchBox({
  value,
  onChange,
  placeholder,
  widthClassName = "w-28",
}: {
  value: string;
  onChange: (v: string) => void;
  placeholder: string;
  widthClassName?: string;
}) {
  return (
    <div className="flex h-9 items-center gap-1.5 rounded-md border border-hairline bg-card px-2">
      <Search className="h-3.5 w-3.5 text-muted-foreground" />
      <input
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder={placeholder}
        className={`${widthClassName} bg-transparent text-[11.5px] outline-none placeholder:text-muted-foreground/70`}
      />
    </div>
  );
}

/** A `<select>` with a small caption above it -- without this, four unlabeled dropdowns in a
 * row (cap band, move, P/E, sector) are only self-describing if you already know what each one
 * filters. */
export function LabeledSelect({
  label,
  value,
  onChange,
  options,
}: {
  label: string;
  value: string;
  onChange: (v: string) => void;
  options: string[];
}) {
  return (
    <div className="flex flex-col gap-1">
      <span className="mono text-[9.5px] tracking-wider text-muted-foreground/70 uppercase">
        {label}
      </span>
      <select
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className="h-9 rounded-md border border-hairline bg-card px-2 text-[11.5px] outline-none focus:border-primary"
      >
        {options.map((o) => (
          <option key={o}>{o}</option>
        ))}
      </select>
    </div>
  );
}
