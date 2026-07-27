import { apiGet, apiPost } from "./api-client";

/** What the terminal can observe. Volatility is deliberately absent from this list — the
 *  realised figures below are what the stock HAS done, offered as suggestions to choose from. */
export type OptionInputs = {
  ticker: string;
  asOf: string;
  spot: number | null;
  spotSource: string;
  dividendYield: number | null;
  dividendYieldSource: string;
  curve: Record<string, number>;
  realisedVolatility: Record<string, number | null>;
  realisedVolatilityWindowsUsed: number;
  note: string;
};

export type OptionKind = "call" | "put";
export type OptionStyle = "european" | "american";

export type OptionRequest = {
  ticker?: string;
  spot?: number;
  strike: number;
  expiry: string;
  volatility: number;
  kind: OptionKind;
  style: OptionStyle;
  riskFreeRate?: number;
  dividendYield?: number;
  marketPrice?: number;
};

export type OptionGreeks = {
  delta: number;
  gamma: number;
  vegaPer1Pct: number;
  thetaPerDay: number;
  rhoPer1Pct: number;
};

export type OptionPrice = {
  ticker: string | null;
  asOf: string;
  spot: number;
  spotSource: string;
  strike: number;
  expiry: string;
  yearsToExpiry: number;
  riskFreeRate: number;
  riskFreeRateSource: string;
  dividendYield: number;
  dividendYieldSource: string;
  volatility: number;
  volatilitySource: string;
  kind: OptionKind;
  style: OptionStyle;
  price: number;
  intrinsic: number;
  timeValue: number;
  forward: number;
  greeks: OptionGreeks;
  impliedVolatility: number | null;
  impliedVolatilityNote: string | null;
  putCallParityGap: number | null;
  counterpartPrice: number | null;
  note: string;
};

export const optionsRepository = {
  inputs: (ticker: string) =>
    apiGet<OptionInputs>(`/api/options/inputs/${encodeURIComponent(ticker)}`),
  price: (req: OptionRequest) => apiPost<OptionPrice>("/api/options/price", req),
};
