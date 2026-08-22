import type { SecInsiderTx } from "@/lib/repositories/types";

/**
 * How a Form 4 transaction is described, coloured and priced on the SEC panel.
 *
 * Lifted out of sec-panel.tsx so the decisions can be tested directly. They are decisions about
 * what the terminal ASSERTS, not about layout, and each one was wrong before:
 *
 * The Type column rendered `tx.ad === "A" ? "Buy" : "Sell"`. `ad` is the acquired/disposed flag,
 * not bought/sold. So a grant (code A) read "Buy" at $0.00 -- an insider acquiring stock for
 * free; shares withheld for tax (code F) read "Sell", which is the most over-read signal on the
 * panel; and a row whose `ad` element is absent -- the parser defaults it to "" -- fell into the
 * else branch and asserted a sale for a transaction nobody had identified.
 */

/** Only P and S are open-market trades. Nothing else may say Buy or Sell. */
export function txType(tx: SecInsiderTx): string {
  if (tx.code === "P") return "Buy";
  if (tx.code === "S") return "Sell";
  if (tx.label) return tx.label;
  // An unrecognised code shows the raw code rather than a guess -- the same choice
  // SecFilingItem makes for 8-K items, where an unknown item keeps its number.
  return tx.code ? `Code ${tx.code}` : "—";
}

/** Green and red are a claim too: they read as bought and sold, so only P and S earn them. */
export function txTone(tx: SecInsiderTx): "text-up" | "text-down" | "text-muted-foreground" {
  if (tx.code === "P") return "text-up";
  if (tx.code === "S") return "text-down";
  return "text-muted-foreground";
}

/**
 * A price is shown only where the filing means one.
 *
 * `priceIsConsideration` is three-valued and each value renders differently:
 *   false -- no consideration passed (gift, award, tax withholding), so a 0.00 is the filing
 *            being CORRECT and the label already explains it; a figure would read as a trade.
 *   true  -- a price belongs on this code, so a 0.00 is an ABSENT price, not a free trade.
 *   null  -- the server cannot tell (unknown code, or one answered by a footnote), so no claim
 *            is made either way.
 * A bare 0.00 is wrong in all three, and that zero is what the product review caught.
 */
export function txPrice(tx: SecInsiderTx, fmt: (n: number) => string): string {
  if (tx.price == null) return "—";
  if (tx.priceIsConsideration === false) return "—";
  if (tx.price === 0) return "—";
  return fmt(tx.price);
}

/** Hover text: the label when known, otherwise enough to look the code up. */
export function txTitle(tx: SecInsiderTx): string {
  return tx.label ?? `Form 4 transaction code ${tx.code || "?"}`;
}
