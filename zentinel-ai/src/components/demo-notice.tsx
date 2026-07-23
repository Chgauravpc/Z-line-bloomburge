import { FlaskConical } from "lucide-react";

/**
 * Marks a surface whose *content* is sample data rather than anything the backend holds.
 *
 * The terminal has three of these -- the portfolio book, the screener list, and the order
 * ticket -- and none of them had any hardware behind them: no `/api/portfolio`, no
 * `/api/screener`, no order endpoint. They still rendered like the real tabs, so a freshly
 * registered account opened PORT&RISK to six holdings and $479,140 of market value it had
 * never bought.
 *
 * That is the same failure the modeling copilot exists to prevent, one layer up: invented
 * figures sitting beside real ones, borrowing their credibility. The depth ladder already
 * does the right thing -- it says "Synthetic order book -- real L2 data requires a paid
 * market-data feed" -- so this is that disclosure, made reusable and applied to the rest.
 *
 * This is a label, not a fix. Wiring these to real endpoints is a separate piece of work;
 * until then the honest thing is to say so where it is read, not only in the docs.
 */
export function DemoNotice({ children }: { children: React.ReactNode }) {
  return (
    // Existing tokens only -- the palette has no "warning" colour, and inventing one for a
    // single component is how design systems drift.
    <div className="mb-4 flex items-start gap-2 rounded-md border border-hairline bg-surface px-3 py-2 text-[11px] leading-relaxed text-muted-foreground">
      <FlaskConical className="mt-0.5 h-3.5 w-3.5 shrink-0 text-muted-foreground" />
      <p>
        <span className="font-semibold text-foreground">Sample data.</span> {children}
      </p>
    </div>
  );
}
