import { describe, expect, it } from "vitest";

import { txPrice, txTitle, txTone, txType } from "@/lib/form4";
import type { SecInsiderTx } from "@/lib/repositories/types";

function tx(over: Partial<SecInsiderTx>): SecInsiderTx {
  return {
    owner: "Doe John",
    date: "2026-05-27",
    code: "S",
    label: "Open-market sale",
    ad: "D",
    priceIsConsideration: true,
    shares: 1000,
    price: 212.34,
    link: "https://sec.gov/x",
    ...over,
  };
}

const fmt = (n: number) => n.toFixed(2);

describe("the Type column says what the filing says", () => {
  it("calls an open-market purchase a Buy and a sale a Sell", () => {
    expect(txType(tx({ code: "P", label: "Open-market purchase", ad: "A" }))).toBe("Buy");
    expect(txType(tx({ code: "S" }))).toBe("Sell");
  });

  it("does not call a grant a Buy", () => {
    // The live defect: `ad === "A" ? "Buy" : "Sell"` rendered an award as an insider buying
    // stock, at $0.00 -- a purchase for free.
    const award = tx({
      code: "A",
      label: "Grant or award",
      ad: "A",
      price: 0,
      priceIsConsideration: false,
    });
    expect(txType(award)).toBe("Grant or award");
    expect(txType(award)).not.toBe("Buy");
  });

  it("does not call shares withheld for tax a Sell", () => {
    // The sharper half: an insider "selling" is the most over-read signal on the panel, and a
    // withholding is not a decision to sell anything.
    const withheld = tx({
      code: "F",
      label: "Shares withheld for tax",
      ad: "D",
      priceIsConsideration: false,
    });
    expect(txType(withheld)).toBe("Shares withheld for tax");
    expect(txType(withheld)).not.toBe("Sell");
  });

  it("shows the raw code rather than guessing when the code is unrecognised", () => {
    expect(txType(tx({ code: "Q", label: null, priceIsConsideration: null }))).toBe("Code Q");
  });

  it("asserts nothing at all when even the code is missing", () => {
    // A row whose ad element is absent used to fall through to the else branch and claim a
    // sale for a transaction nobody had identified.
    expect(txType(tx({ code: "", label: null, ad: "", priceIsConsideration: null }))).toBe("—");
  });
});

describe("colour is a claim too", () => {
  it("greens a purchase and reds a sale", () => {
    expect(txTone(tx({ code: "P" }))).toBe("text-up");
    expect(txTone(tx({ code: "S" }))).toBe("text-down");
  });

  it("leaves everything else neutral", () => {
    // Green on a grant reads as a bought position even when the word beside it does not.
    for (const code of ["A", "F", "G", "M", "Q", ""]) {
      expect(txTone(tx({ code }))).toBe("text-muted-foreground");
    }
  });
});

describe("a price is shown only where the filing means one", () => {
  it("shows a real trade price", () => {
    expect(txPrice(tx({ code: "S", price: 212.34 }), fmt)).toBe("212.34");
  });

  it("shows a dash for a gift at zero rather than a free trade", () => {
    // The $0.00 the product review caught. The filing is CORRECT here -- a gift has no price --
    // and the label already explains it, so a figure would be the misleading part.
    expect(txPrice(tx({ code: "G", price: 0, priceIsConsideration: false }), fmt)).toBe("—");
  });

  it("shows a dash when a price BELONGS on the code but reads zero", () => {
    // A sale at 0.00 is an absent price, not a sale for nothing.
    expect(txPrice(tx({ code: "S", price: 0, priceIsConsideration: true }), fmt)).toBe("—");
  });

  it("shows a dash when the server cannot tell", () => {
    expect(txPrice(tx({ code: "J", price: 0, priceIsConsideration: null }), fmt)).toBe("—");
  });

  it("suppresses a withholding price even though it is non-zero", () => {
    // Issuers often state the market value used to compute a withholding. Rendering it beside
    // open-market trades would read as a sale at that price.
    expect(txPrice(tx({ code: "F", price: 296.42, priceIsConsideration: false }), fmt)).toBe("—");
  });

  it("shows a dash for a missing price", () => {
    expect(txPrice(tx({ price: null }), fmt)).toBe("—");
  });
});

describe("hover text", () => {
  it("uses the label when there is one, and the code when there is not", () => {
    expect(txTitle(tx({ label: "Gift" }))).toBe("Gift");
    expect(txTitle(tx({ code: "Q", label: null }))).toBe("Form 4 transaction code Q");
    expect(txTitle(tx({ code: "", label: null }))).toBe("Form 4 transaction code ?");
  });
});
