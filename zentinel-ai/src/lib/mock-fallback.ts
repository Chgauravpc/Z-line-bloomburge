import type {
  AlertItem,
  EconResponse,
  FeedItem,
  HistoryPoint,
  HistoryResponse,
  NewsItem,
  SecResponse,
  UniverseItem,
  WorldResponse,
} from "./repositories/types";

function mulberry32(seed: number) {
  return function () {
    let t = (seed += 0x6d2b79f5);
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function seedFor(s: string): number {
  return [...s].reduce((a, c) => a + c.charCodeAt(0), 0);
}

const SECTORS = [
  "Technology",
  "Financials",
  "Health Care",
  "Energy",
  "Consumer",
  "Industrials",
  "Communication",
] as const;

const MOCK_NAMES: [string, string, (typeof SECTORS)[number]][] = [
  ["AAPL", "Apple Inc.", "Technology"],
  ["MSFT", "Microsoft Corp.", "Technology"],
  ["NVDA", "NVIDIA Corp.", "Technology"],
  ["GOOGL", "Alphabet Inc.", "Communication"],
  ["AMZN", "Amazon.com Inc.", "Consumer"],
  ["META", "Meta Platforms", "Communication"],
  ["TSLA", "Tesla, Inc.", "Consumer"],
  ["AVGO", "Broadcom Inc.", "Technology"],
  ["AMD", "Advanced Micro Devices", "Technology"],
  ["NFLX", "Netflix, Inc.", "Communication"],
  ["JPM", "JPMorgan Chase", "Financials"],
  ["V", "Visa Inc.", "Financials"],
  ["MA", "Mastercard Inc.", "Financials"],
  ["BAC", "Bank of America", "Financials"],
  ["GS", "Goldman Sachs", "Financials"],
  ["WFC", "Wells Fargo", "Financials"],
  ["LLY", "Eli Lilly & Co.", "Health Care"],
  ["UNH", "UnitedHealth Group", "Health Care"],
  ["JNJ", "Johnson & Johnson", "Health Care"],
  ["PFE", "Pfizer Inc.", "Health Care"],
  ["ABBV", "AbbVie Inc.", "Health Care"],
  ["XOM", "Exxon Mobil Corp.", "Energy"],
  ["CVX", "Chevron Corp.", "Energy"],
  ["COP", "ConocoPhillips", "Energy"],
  ["WMT", "Walmart Inc.", "Consumer"],
  ["COST", "Costco Wholesale", "Consumer"],
  ["HD", "Home Depot Inc.", "Consumer"],
  ["PG", "Procter & Gamble", "Consumer"],
  ["KO", "Coca-Cola Co.", "Consumer"],
  ["PEP", "PepsiCo Inc.", "Consumer"],
  ["BA", "Boeing Co.", "Industrials"],
  ["CAT", "Caterpillar Inc.", "Industrials"],
  ["GE", "GE Aerospace", "Industrials"],
  ["HON", "Honeywell Intl.", "Industrials"],
  ["UPS", "United Parcel Service", "Industrials"],
  ["RTX", "RTX Corp.", "Industrials"],
  ["ORCL", "Oracle Corp.", "Technology"],
  ["CRM", "Salesforce Inc.", "Technology"],
  ["ADBE", "Adobe Inc.", "Technology"],
  ["INTC", "Intel Corp.", "Technology"],
  ["CSCO", "Cisco Systems", "Technology"],
  ["IBM", "IBM Corp.", "Technology"],
  ["PLTR", "Palantir Technologies", "Technology"],
  ["COIN", "Coinbase Global", "Financials"],
  ["DIS", "Walt Disney Co.", "Communication"],
  ["VZ", "Verizon Comms.", "Communication"],
  ["T", "AT&T Inc.", "Communication"],
  ["CMCSA", "Comcast Corp.", "Communication"],
  ["MRK", "Merck & Co.", "Health Care"],
  ["TMO", "Thermo Fisher", "Health Care"],
  ["NEE", "NextEra Energy", "Energy"],
  ["SCHW", "Charles Schwab", "Financials"],
  ["C", "Citigroup Inc.", "Financials"],
  ["MS", "Morgan Stanley", "Financials"],
  ["DE", "Deere & Co.", "Industrials"],
  ["MMM", "3M Company", "Industrials"],
  ["F", "Ford Motor Co.", "Consumer"],
  ["GM", "General Motors", "Consumer"],
  ["UBER", "Uber Technologies", "Technology"],
  ["SHOP", "Shopify Inc.", "Technology"],
  ["NOW", "ServiceNow Inc.", "Technology"],
  ["QCOM", "Qualcomm Inc.", "Technology"],
];

function todayOffset(days: number): string {
  const d = new Date();
  d.setDate(d.getDate() + days);
  return d.toISOString().slice(0, 10);
}

let _universe: UniverseItem[] | null = null;

export function mockUniverse(): UniverseItem[] {
  if (_universe) return _universe;
  _universe = MOCK_NAMES.map(([t, n, s], i) => {
    const rnd = mulberry32(seedFor(t));
    const price = 20 + rnd() * 480;
    const chg = (rnd() - 0.5) * 6;
    const sharesOutstandingB = 0.3 + rnd() * 12;
    const mc = price * sharesOutstandingB;
    const pe = 8 + rnd() * 45;
    const beta = 0.5 + rnd() * 1.5;
    const eDatePast = rnd() > 0.5;
    const eps = 0.5 + rnd() * 8;
    const epsE = eps * (0.9 + rnd() * 0.2);
    return {
      r: i + 1,
      t,
      n,
      s,
      p: Math.round(price * 100) / 100,
      chg: Math.round(chg * 100) / 100,
      mc: Math.round(mc * 10) / 10,
      pe: Math.round(pe * 10) / 10,
      div: rnd() > 0.4 ? Math.round(rnd() * 3 * 100) / 100 : 0,
      hi52: Math.round(price * (1.1 + rnd() * 0.25) * 100) / 100,
      lo52: Math.round(price * (0.6 + rnd() * 0.2) * 100) / 100,
      beta: Math.round(beta * 100) / 100,
      eps: Math.round(eps * 100) / 100,
      epsE: Math.round(epsE * 100) / 100,
      rev: Math.round(mc * 0.3 * 100) / 100,
      revE: null,
      eDate: todayOffset(eDatePast ? -Math.floor(rnd() * 30) - 1 : Math.floor(rnd() * 45) + 1),
      eDatePast,
      shares: Math.round((mc * 1e9) / price),
      epsTTM: Math.round(eps * 4 * 100) / 100,
    };
  });
  return _universe;
}

export function mockFeed(): FeedItem[] {
  return mockUniverse().map((r) => {
    const p = r.p ?? 100;
    const sp = p * 0.0006 + 0.01;
    return {
      sym: r.t,
      p,
      bid: Math.round((p - sp / 2) * 100) / 100,
      ask: Math.round((p + sp / 2) * 100) / 100,
      chg: r.chg ?? 0,
      vol: Math.floor(1_000_000 + mulberry32(seedFor(r.t))() * 40_000_000),
      bidAskSynthetic: true,
    };
  });
}

export function mockHistory(ticker: string, period: string): HistoryResponse {
  const pointCounts: Record<string, number> = {
    "1D": 78,
    "5D": 130,
    "1M": 22,
    "3M": 64,
    "6M": 128,
    YTD: 150,
    "1Y": 252,
    "5Y": 260,
    MAX: 300,
  };
  const n = pointCounts[period] ?? 60;
  const target = mockUniverse().find((r) => r.t === ticker)?.p ?? 100 + (seedFor(ticker) % 400);
  const rnd = mulberry32(seedFor(ticker + period));
  const points: HistoryPoint[] = [];
  let price = target;
  const now = Date.now();
  const stepMs = period === "1D" ? 5 * 60_000 : 86_400_000;
  for (let i = n - 1; i >= 0; i--) {
    const drift = (rnd() - 0.48) * target * 0.02;
    const o = price;
    const c = Math.max(1, o + drift);
    const h = Math.max(o, c) + rnd() * target * 0.01;
    const l = Math.min(o, c) - rnd() * target * 0.01;
    const v = Math.floor(1_000_000 + rnd() * 5_000_000);
    points.push({ t: new Date(now - i * stepMs).toISOString(), o, h, l, c, v });
    price = c;
  }

  const shift = target - points[points.length - 1].c;
  for (const p of points) {
    p.o = round2(Math.max(0.01, p.o + shift));
    p.h = round2(Math.max(0.01, p.h + shift));
    p.l = round2(Math.max(0.01, p.l + shift));
    p.c = round2(Math.max(0.01, p.c + shift));
  }

  return { ticker, period, fallback: null, points };
}

function round2(n: number): number {
  return Math.round(n * 100) / 100;
}

export function mockWorld(): WorldResponse {
  const rnd = mulberry32(7);
  const mk = (n: string, v: number) => ({
    n,
    v: round2(v * (0.97 + rnd() * 0.06)),
    c: round2((rnd() - 0.5) * 3),
  });
  return {
    asOf: new Date().toISOString(),
    idx: [
      mk("S&P 500", 5900),
      mk("Nasdaq 100", 20600),
      mk("Dow Jones", 43200),
      mk("Russell 2000", 2300),
      mk("VIX", 14.2),
    ],
    fx: [
      mk("EUR/USD", 1.08),
      mk("USD/JPY", 152.3),
      mk("GBP/USD", 1.27),
      mk("USD/CNY", 7.24),
      mk("DXY", 104.1),
    ],
    cmd: [
      mk("Crude Oil (WTI)", 78.4),
      mk("Gold", 2650),
      mk("Silver", 31.2),
      mk("Natural Gas", 2.9),
      mk("Copper", 4.3),
    ],
    cry: [mk("Bitcoin", 96000), mk("Ethereum", 3400), mk("Solana", 210), mk("XRP", 1.9)],
  };
}

export function mockEcon(): EconResponse {
  const rnd = mulberry32(11);
  const tenors = ["1M", "3M", "6M", "1Y", "2Y", "5Y", "10Y", "30Y"];
  let base = 4.3;
  const yields = tenors.map((t) => {
    base += (rnd() - 0.55) * 0.15;
    return { t, r: round2(base), stale: false };
  });
  return {
    asOf: new Date().toISOString(),
    yields,
    macros: [
      { l: "CPI YoY", v: "2.9%", stale: false },
      { l: "Core PCE YoY", v: "2.6%", stale: false },
      { l: "Unemployment", v: "4.1%", stale: false },
      { l: "Fed Funds", v: "4.50%", stale: false },
      { l: "GDP QoQ (ann.)", v: "2.4%", stale: false },
      { l: "2/10 SPREAD", v: round2((yields[6].r ?? 0) - (yields[4].r ?? 0)) + "bp", stale: false },
    ],
  };
}

export function mockNews(): NewsItem[] {
  const items: { title: string; summary: string; source: string; tickers: string[] }[] = [
    {
      title: "Fed signals patient stance as core inflation moderates",
      summary: "Policymakers keep rates on hold, citing gradual progress on inflation.",
      source: "Wire",
      tickers: [],
    },
    {
      title: "NVIDIA supplier ecosystem sees record capex on AI demand",
      summary: "Foundry and memory partners confirm expanded allocations.",
      source: "Wire",
      tickers: ["NVDA", "AVGO", "AMD"],
    },
    {
      title: "Tesla expands robotaxi pilot to additional metros",
      summary: "Management targets broader rollout by year-end.",
      source: "Wire",
      tickers: ["TSLA"],
    },
    {
      title: "Regional banks rally on stabilizing net interest margins",
      summary: "Deposit costs ease as the rate-cut cycle continues.",
      source: "Wire",
      tickers: ["JPM", "WFC", "BAC"],
    },
    {
      title: "Energy majors trim capex guidance for next fiscal year",
      summary: "Producers prioritize shareholder returns over new drilling.",
      source: "Wire",
      tickers: ["XOM", "CVX"],
    },
    {
      title: "Palantir wins expanded government logistics contract",
      summary: "Multi-year award extends its federal AI platform footprint.",
      source: "Wire",
      tickers: ["PLTR"],
    },
  ];
  return items.map((n, i) => ({
    id: `mock-${i}`,
    title: n.title,
    summary: n.summary,
    link: null,
    source: n.source,
    pubDate: new Date(Date.now() - i * 45 * 60_000).toISOString(),
    tickers: n.tickers,
    tagTicker: n.tickers[0] ?? null,
    tagName: null,
    tagChg: null,
  }));
}

export function mockAlerts(): AlertItem[] {
  return mockUniverse()
    .filter((r) => Math.abs(r.chg ?? 0) > 3)
    .slice(0, 10)
    .map((r) => ({ t: r.t, n: r.n, s: r.s, p: r.p, chg: r.chg ?? 0 }));
}

export function mockSec(ticker: string): SecResponse {
  const row = mockUniverse().find((r) => r.t === ticker);
  return {
    ticker,
    facts: {},
    filings: [],
    keyForms: {},
    meta: {
      name: row?.n ?? ticker,
      sic: null,
      sicDescription: row?.s ?? null,
      fiscalYearEnd: null,
      category: null,
      entityType: null,
      exchanges: [],
      stateOfIncorporation: null,
      formerNames: [],
      hasInsiderFilings: false,
    },
    insider: [],
    segments: {},
    exhibit21: [],
  };
}
