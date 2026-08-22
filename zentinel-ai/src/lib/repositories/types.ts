export type UniverseItem = {
  r: number;
  t: string;
  n: string;
  s: string;
  p: number | null;
  chg: number | null;
  mc: number | null;
  pe: number | null;
  div: number | null;
  hi52: number | null;
  lo52: number | null;
  beta: number | null;
  eps: number | null;
  epsE: number | null;
  rev: number | null;
  revE: number | null;
  eDate: string | null;
  eDatePast: boolean;
  shares: number | null;
  epsTTM: number | null;
};

export type HistoryPoint = {
  t: string;
  o: number;
  h: number;
  l: number;
  c: number;
  v: number;
};

export type HistoryResponse = {
  ticker: string;
  period: string;
  fallback: string | null;
  points: HistoryPoint[];
};

export type HistoryPeriod = "1D" | "5D" | "1M" | "3M" | "6M" | "YTD" | "1Y" | "5Y" | "MAX";

export type WorldRow = {
  n: string;
  sym: string;
  v: number;
  c: number;
};

export type WorldResponse = {
  asOf: string | null;
  idx: WorldRow[];
  fx: WorldRow[];
  cmd: WorldRow[];
  cry: WorldRow[];
};

export type YieldPoint = {
  t: string;
  r: number | null;
  stale: boolean;
};

export type MacroTile = {
  l: string;
  v: string;
  stale: boolean;
};

export type EconResponse = {
  asOf: string | null;
  yields: YieldPoint[];
  macros: MacroTile[];
};

export type NewsItem = {
  id: string;
  title: string;
  summary: string | null;
  link: string | null;
  source: string;
  pubDate: string | null;
  tickers: string[];
  tagTicker: string | null;
  tagName: string | null;
  tagChg: number | null;
};

export type AlertItem = {
  t: string;
  n: string;
  s: string;
  p: number | null;
  chg: number;
};

export type SecRestatement = {
  start: string | null;
  end: string;
  from: number | null;
  to: number | null;
  filed: string | null;
};

/**
 * Filing provenance for one figure: which XBRL tag, which filing, and -- the part the panel
 * needs -- which PERIOD it covers.
 *
 * `basis` is the whole reason this type is declared. "EPS (diluted) 2.02" beside "EPS (TTM) 8.71"
 * reads as a data error until you know the first is one as-filed quarter and the second is twelve
 * months; the server has always known which, and the frontend contract simply did not carry it.
 * A figure this module computed instead of reading carries `derived`/`from` and no `tag`, so it
 * can never be shown as a filing line.
 */
export type SecSource = {
  tag?: string | null;
  form?: string | null;
  fy?: number | null;
  fp?: string | null;
  end?: string | null;
  accn?: string | null;
  url?: string | null;
  /** Absent when the filer's own dates do not identify a quarter or a year. Do not guess. */
  basis?: "annual" | "quarterly" | "instant" | "ltm";
  derived?: string;
  from?: string[];
  note?: string;
};

export type SecFacts = {
  rev: number | null;
  netIncome: number | null;
  eps: number | null;
  epsTTM: number | null;
  shares: number | null;
  assets: number | null;
  liabilities: number | null;
  equity: number | null;
  asOf: string | null;
  trend: { end: string; rev: number | null }[];
  restated: { rev: SecRestatement[]; eps: SecRestatement[] };
  /** Keyed by field name. Optional because a filer with no facts comes back as `{}`. */
  sources?: Record<string, SecSource>;
  provenance?: SecProvenance;
};

/**
 * How much of the payload traces to a filing. Counts, not a confidence score: `reportedPct` says
 * what share of the figures served were read from a filing rather than computed from other
 * figures. It says nothing about whether the filer's number is right, or how old it is -- `asOf`,
 * `basis` and `restated` carry those separately.
 */
export type SecProvenance = {
  figuresServed: number;
  reported: number;
  /** Arithmetic over reported figures, naming its inputs. Not an estimate. */
  derived: number;
  /** Served with no provenance entry at all. Should be zero; non-zero is a server bug. */
  untraced: number;
  notReported: string[];
  basisStated: number;
  reportedPct: number | null;
  /** Restatement history is built for these fields only -- an empty `restatedFigures` is not a
   *  payload-wide all-clear. */
  restatementCheckedFor: string[];
  restatedFigures: string[];
};

export type SecFilingItem = { code: string; label: string | null };

export type SecFiling = {
  form: string;
  baseForm: string;
  isAmendment: boolean;
  filingDate: string;
  acceptedAt: string | null;
  reportDate: string | null;
  items: SecFilingItem[];
  desc: string | null;
  accn: string;
  primaryDocument: string;
  url: string;
};

export type SecMeta = {
  name: string | null;
  sic: string | null;
  sicDescription: string | null;
  fiscalYearEnd: string | null;
  category: string | null;
  entityType: string | null;
  exchanges: string[];
  stateOfIncorporation: string | null;
  formerNames: string[];
  hasInsiderFilings: boolean;
};

export type SecInsiderTx = {
  owner: string;
  date: string;
  /** Form 4 Table I transaction code. This -- not `ad` -- is what the transaction WAS. */
  code: string;
  /** Acquired ("A") or disposed ("D"). Direction only: a grant and a purchase are both "A". */
  ad: string;
  /** Plain reading of `code`, or null for a code the server does not map. */
  label: string | null;
  /**
   * Whether a price on this line is a price actually paid or received. `false` means a $0.00 is
   * the filing's complete answer (a gift, an award, shares withheld for tax); `null` means the
   * code does not settle it. Only `false` may suppress a zero -- a zero on a PURCHASE is the one
   * worth looking at.
   */
  impliesPrice: boolean | null;
  shares: number | null;
  price: number | null;
  link: string;
};

export type SecSegments = {
  periods: string[];
  rows: { segment: string; values: (number | null)[] }[];
  form?: string;
  filingDate?: string;
  url?: string;
};

export type SecSubsidiary = { name: string; jurisdiction: string };

export type SecResponse = {
  ticker: string;
  facts: SecFacts | Record<string, never>;
  filings: SecFiling[];
  keyForms: Record<string, SecFiling>;
  meta: SecMeta;
  insider: SecInsiderTx[];
  segments: SecSegments | Record<string, never>;
  exhibit21: SecSubsidiary[];
};

export type MeResponse = {
  username: string;
};

export type MessageOut = {
  id: number;
  senderUsername: string;
  recipientUsername: string;
  msgType: number;
  ciphertext: string;
  createdAt: string;
};

// `signature` is an ed25519 signature (by the publisher's own identity key) over
// `${keyId}:${publicKey}` -- see server/db.py migration 3 and zentinel-ai's messenger.ts.
export type OneTimeKeyIn = { keyId: string; publicKey: string; signature: string };
export type OneTimeKeyOut = { keyId: string; publicKey: string; signature: string };

export type PublishKeysRequest = {
  identityCurve25519: string;
  identityEd25519: string;
  oneTimeKeys: OneTimeKeyIn[];
};

export type ClaimResponse = {
  identityCurve25519: string;
  identityEd25519: string;
  oneTimeKey: OneTimeKeyOut | null;
};

export type IdentityResponse = {
  identityCurve25519: string;
  identityEd25519: string;
};

/** One prior turn replayed to the copilot so a follow-up question keeps its referent. */
export type CopilotTurn = {
  role: "user" | "assistant";
  content: string;
};

export type CopilotResponse = {
  answer: string;
};

export type ModelDownload = {
  token: string;
  filename: string;
  url: string;
};

export type ModelChatResponse = {
  answer: string;
  /** Present only on the turn where the copilot actually built a workbook. */
  download?: ModelDownload;
};

/** The upload endpoint answers 200 either way -- `error` is a rejection the user reads. */
export type ModelUploadResponse = {
  uploadToken?: string;
  filename?: string;
  periods?: string[];
  rowCount?: number;
  summary?: string;
  error?: string;
};

export type ModelChatTurn = {
  role: "user" | "assistant";
  content: string;
};

export type QuoteSnapshotMessage = {
  type: "snapshot";
  d: Record<string, [number, number, number]>;
};
export type QuoteTickMessage = {
  type: "q";
  d: Record<string, [number, number]>;
};
export type QuoteStreamMessage = QuoteSnapshotMessage | QuoteTickMessage;

export type IncomingMessageEvent = {
  type: "message";
} & MessageOut;

/**
 * Stock Analyser (risk/return report). Every number here is server-computed from real
 * data (price history, SEC facts, filing text) -- the LLM narrates and cites, it never
 * originates a figure. `methodology` on the scenario table exists so the frontend can
 * never accidentally drop the "this is not a forecast" caveat.
 */

export type ScoreCategory =
  "strong_positive" | "moderate_positive" | "neutral" | "moderate_negative" | "strong_negative";

export type AnalysisScore = {
  key: "financial_strength" | "valuation" | "risk" | "momentum" | "ai_confidence";
  label: string;
  value: number | null;
  category: ScoreCategory;
  rationale: string | null;
};

export type RiskFactor = {
  id: string;
  label: string;
  severity: "low" | "moderate" | "high";
  explanation: string;
  source: "quant" | "fundamental" | "filing" | "news";
};

export type QuantRiskMeasure = {
  label: string;
  value: number | null;
  unit: string | null;
};

export type RatioGroup = "profitability" | "liquidity" | "leverage" | "efficiency";

export type RatioMetric = {
  label: string;
  value: number | null;
  unit: string | null;
  group: RatioGroup;
};

export type ScenarioCase = "bear" | "base" | "bull";

export type ScenarioRow = {
  case: ScenarioCase;
  estReturnPct: number | null;
  estValue: number | null;
  gainLoss: number | null;
};

export type NewsFactorTone = "supporting" | "weakening" | "neutral";

export type NewsFactor = {
  id: string;
  title: string;
  link: string | null;
  source: string;
  pubDate: string | null;
  tone: NewsFactorTone;
};

export type AnalysisRequest = {
  ticker: string;
  capital: number;
  horizonMonths: number;
};

export type AnalysisReport = {
  ticker: string;
  companyName: string | null;
  asOf: string | null;
  capital: number;
  horizonMonths: number;
  methodology: string;
  scores: AnalysisScore[];
  riskFactors: RiskFactor[];
  quantRisk: QuantRiskMeasure[];
  ratios: RatioMetric[];
  scenarios: ScenarioRow[];
  newsFactors: NewsFactor[];
  narrative: string | null;
  disclaimer: string;
};

/** One prior turn replayed to the analyser's Q&A so a follow-up keeps its referent. */
export type AnalysisTurn = {
  role: "user" | "assistant";
  content: string;
};

export type AnalysisAskRequest = {
  ticker: string;
  capital: number;
  horizonMonths: number;
  question: string;
  history: AnalysisTurn[];
};

export type AnalysisAskResponse = {
  answer: string;
};
