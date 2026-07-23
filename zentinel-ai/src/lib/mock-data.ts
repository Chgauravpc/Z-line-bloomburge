export type Candle = { t: number; o: number; h: number; l: number; c: number; v: number };

function mulberry32(seed: number) {
  return function () {
    let t = (seed += 0x6d2b79f5);
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

export function generateCandles(symbol: string, points = 90, base = 100): Candle[] {
  const seed = [...symbol].reduce((a, c) => a + c.charCodeAt(0), 0);
  const rnd = mulberry32(seed);
  const out: Candle[] = [];
  let price = base;
  const now = Date.now();
  for (let i = points - 1; i >= 0; i--) {
    const drift = (rnd() - 0.48) * base * 0.02;
    const o = price;
    const c = Math.max(1, o + drift);
    const h = Math.max(o, c) + rnd() * base * 0.01;
    const l = Math.min(o, c) - rnd() * base * 0.01;
    const v = Math.floor(1_000_000 + rnd() * 5_000_000);
    out.push({ t: now - i * 86_400_000, o, h, l, c, v });
    price = c;
  }
  return out;
}

export type ScreenerRow = {
  symbol: string;
  name: string;
  price: number;
  changePct: number;
  marketCap: number;
  pe: number;
  sector: string;
  aiSignals: { label: string; kind: "sentiment" | "filing" | "flow" | "dev" | "insider" }[];
};

export const SCREENER: ScreenerRow[] = [
  {
    symbol: "IONQ",
    name: "IonQ Inc.",
    price: 42.11,
    changePct: 4.22,
    marketCap: 8_400,
    pe: -32.1,
    sector: "Quantum",
    aiSignals: [
      { label: "Sentiment spike", kind: "sentiment" },
      { label: "Dev activity surge", kind: "dev" },
    ],
  },
  {
    symbol: "RXRX",
    name: "Recursion Pharma",
    price: 8.44,
    changePct: -2.11,
    marketCap: 2_100,
    pe: -8.4,
    sector: "Biotech AI",
    aiSignals: [{ label: "Unusual 8-K filing", kind: "filing" }],
  },
  {
    symbol: "PATH",
    name: "UiPath Inc.",
    price: 14.22,
    changePct: 1.12,
    marketCap: 7_800,
    pe: 41.2,
    sector: "Software",
    aiSignals: [{ label: "Insider buying", kind: "insider" }],
  },
  {
    symbol: "SMCI",
    name: "Super Micro Computer",
    price: 61.44,
    changePct: 3.44,
    marketCap: 34_200,
    pe: 22.1,
    sector: "Hardware",
    aiSignals: [
      { label: "Options flow", kind: "flow" },
      { label: "Sentiment spike", kind: "sentiment" },
    ],
  },
  {
    symbol: "APP",
    name: "AppLovin Corp.",
    price: 411.22,
    changePct: 2.31,
    marketCap: 132_000,
    pe: 68.4,
    sector: "AdTech",
    aiSignals: [{ label: "Dev activity surge", kind: "dev" }],
  },
  {
    symbol: "NBIS",
    name: "Nebius Group",
    price: 54.11,
    changePct: -1.44,
    marketCap: 12_800,
    pe: -18.2,
    sector: "AI Infra",
    aiSignals: [
      { label: "Insider buying", kind: "insider" },
      { label: "Sentiment spike", kind: "sentiment" },
    ],
  },
  {
    symbol: "RKLB",
    name: "Rocket Lab USA",
    price: 28.44,
    changePct: 5.11,
    marketCap: 14_200,
    pe: -44.1,
    sector: "Aerospace",
    aiSignals: [{ label: "Unusual 8-K filing", kind: "filing" }],
  },
  {
    symbol: "CRWV",
    name: "CoreWeave Inc.",
    price: 88.22,
    changePct: 6.44,
    marketCap: 42_800,
    pe: -12.2,
    sector: "AI Infra",
    aiSignals: [
      { label: "Options flow", kind: "flow" },
      { label: "Dev activity surge", kind: "dev" },
    ],
  },
];

export type Holding = {
  symbol: string;
  name: string;
  shares: number;
  avgCost: number;
  price: number;
};

export const PORTFOLIO: Holding[] = [
  { symbol: "AAPL", name: "Apple Inc.", shares: 240, avgCost: 178.4, price: 231.44 },
  { symbol: "NVDA", name: "NVIDIA Corp.", shares: 600, avgCost: 88.1, price: 172.08 },
  { symbol: "MSFT", name: "Microsoft Corp.", shares: 120, avgCost: 402.2, price: 512.19 },
  { symbol: "META", name: "Meta Platforms", shares: 80, avgCost: 512.7, price: 748.11 },
  { symbol: "PLTR", name: "Palantir Technologies", shares: 1200, avgCost: 42.1, price: 78.23 },
  { symbol: "AVGO", name: "Broadcom Inc.", shares: 90, avgCost: 188.3, price: 244.11 },
];

export type Order = {
  id: string;
  symbol: string;
  side: "BUY" | "SELL";
  qty: number;
  type: "MKT" | "LMT";
  limit?: number;
  status: "Filled" | "Open" | "Cancelled";
  time: string;
};

export const ORDERS: Order[] = [
  {
    id: "O-8821",
    symbol: "NVDA",
    side: "BUY",
    qty: 100,
    type: "LMT",
    limit: 170.0,
    status: "Open",
    time: "09:41:22",
  },
  {
    id: "O-8820",
    symbol: "AAPL",
    side: "BUY",
    qty: 50,
    type: "MKT",
    status: "Filled",
    time: "09:32:04",
  },
  {
    id: "O-8819",
    symbol: "TSLA",
    side: "SELL",
    qty: 25,
    type: "LMT",
    limit: 415.0,
    status: "Open",
    time: "09:22:47",
  },
  {
    id: "O-8818",
    symbol: "META",
    side: "BUY",
    qty: 20,
    type: "MKT",
    status: "Filled",
    time: "09:11:12",
  },
];

export { fmtUSD, fmtNum, fmtCompact, fmtPct } from "./format";
