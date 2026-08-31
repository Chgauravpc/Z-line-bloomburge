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
  // SEC as-filed quarterly EPS -- a different period than `eps`, never used to fill it in.
  epsFiled: number | null;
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
  c: number | null;
  basis: string;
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

// D4: read from NYSE's own published schedule (holidays and early closes included), never
// inferred from tick silence -- a silent websocket cannot tell a holiday from an outage.
export type MarketState = {
  state: "open" | "pre-market" | "after-hours" | "closed";
  asOf: string;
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

// One entry per figure the payload carries: read from a filing, or explicitly marked as computed
// by the server. A figure with no entry is untraceable and must not be presented as sourced.
//
// `basis` is the field a label depends on, and reading it is not optional. `eps` is one as-filed
// quarter; `epsTTM` is four of them summed -- UNLESS `basis` is "annual", in which case it is a
// single fiscal year and the words "trailing twelve months" would be a false claim. `tag` matters
// for the same reason: the server prefers EarningsPerShareDiluted but falls back to
// EarningsPerShareBasic, so a panel that hardcodes the word "diluted" is asserting something the
// filing may not say. Read the tag rather than assuming it.
export type SecProvenance = {
  tag?: string | null;
  form?: string | null;
  fy?: number | null;
  fp?: string | null;
  end?: string | null;
  accn?: string | null;
  url?: string | null;
  basis?: string;
  derived?: string;
  from?: string[];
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
  // Keyed by the field it describes -- "eps", "epsTTM", "revAnnual" and so on. Optional because a
  // company with no as-filed financials returns an empty facts object, not a populated one.
  sources?: Record<string, SecProvenance>;
  sourcing?: SecSourcing;
};

/**
 * Payload-level counts of how much of `facts` traces to a filing. Named `sourcing` rather than
 * `provenance` because `SecProvenance` above is the per-figure record, and the two are different
 * things: that one says where ONE number came from, this one says how many of them are traceable.
 *
 * Counts, not a confidence score. `reportedPct` is the share of served figures read from a filing
 * rather than computed from other figures; it says nothing about whether the filer's number is
 * right or how old it is. `derived` is arithmetic that names its own inputs -- not an estimate.
 */
export type SecSourcing = {
  figuresServed: number;
  reported: number;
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
  code: string;
  // The Form 4 transaction code in words, or null for a code the server does not recognise -- in
  // which case show the raw `code`, never an invented description.
  label: string | null;
  // Acquired ("A") or disposed ("D"). This is a DIRECTION, not a trade: a grant, a gift and a tax
  // withholding are all acquisitions or disposals, so rendering this field alone as "Buy"/"Sell"
  // describes most of the table wrongly. Use `label` for what the transaction was.
  ad: string;
  // Whether `price` records consideration actually exchanged. Three-valued on purpose:
  //   true  -- a price belongs here, so a 0.00 is an ABSENT price and must not be printed as one
  //   false -- no consideration passed, so a 0.00 is the filing being correct; show the label
  //   null  -- the server cannot tell (an unknown code, or one whose answer is in a footnote)
  // A bare 0.00 is wrong in all three cases; that zero is what the product review caught.
  priceIsConsideration: boolean | null;
  shares: number | null;
  price: number | null;
  link: string;
};

/**
 * A Form 4 Table II row: options, RSUs, warrants, convertibles -- anything whose value derives
 * from the stock rather than being the stock.
 *
 * Kept in its own list, never concatenated with `insider`. A single RSU vesting files BOTH
 * tables for one event (Table II disposes the units, Table I acquires the shares), so summing
 * across them reports twice the activity that happened.
 *
 * `exercisePrice`, `price` and `expires` are frequently null: Form 4 elements routinely carry a
 * footnote reference instead of a value, and a footnote is prose this parser does not read.
 */
export type SecInsiderDerivative = SecInsiderTx & {
  /** What the instrument is -- "Employee Stock Option (Right to Buy)", "Restricted Stock Unit". */
  security: string | null;
  exercisePrice: number | null;
  expires: string | null;
  underlying: string | null;
  underlyingShares: number | null;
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
  insiderDerivative: SecInsiderDerivative[];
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
  /** Which filing lines produced this ratio, and which of its inputs were computed. */
  provenance?: RatioProvenance;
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

/** One input a ratio consumed, and the filing line it was read from. */
export type RatioDriver = {
  driver: string;
  tag?: string;
  form?: string;
  end?: string;
  accn?: string;
  url?: string;
  basis?: string;
  /** Present when the SERVER computed this input rather than reading it (EBITDA, epsTTM). */
  derived?: string;
};

export type RatioProvenance = {
  /** Only the drivers this ratio actually used -- listing the rest would be a false citation. */
  drivers: RatioDriver[];
  /**
   * Inputs that were computed rather than read, from either side of the boundary. An empty
   * array is the strong case: every input is a filing line the reader can open.
   */
  derived: string[];
  /**
   * Flow inputs to this ratio that are as at DIFFERENT period ends -- e.g. a gross profit
   * tagged for a fiscal year divided by a trailing-twelve-month revenue ending three quarters
   * later. Both figures are individually correct as filed; the ratio between them is not
   * comparable. Non-empty means the displayed value should carry a visible caveat.
   *
   * Balance-sheet inputs are excluded: a trailing-twelve-month profit over a period-end equity
   * is the correct construction, not a mismatch.
   */
  mixedPeriods: { driver: string; basis: string; end: string }[];
};

/**
 * Where the report's numbers came from, counted PER CATEGORY.
 *
 * There is deliberately no global "92% primary-sourced" figure, and adding one would undo the
 * point: filing-sourced ratios, price-derived risk measures and an unofficial market feed have
 * three different relationships to a source document, and averaging them yields a plausible
 * number with no defensible basis.
 *
 * This is NOT the AI Confidence score, which lives in `scores` and answers a different question
 * -- how much data was available, rather than where it came from. Render them so a reader can
 * tell those apart.
 */
export type ReportProvenance = {
  fundamentalRatios: {
    total: number;
    everyInputTracedToAFiling: number;
    restingOnADerivedInput: number;
    untraced: (string | null)[];
    /** Labels of ratios whose flow inputs are as at different period ends. */
    builtOnMixedPeriods: (string | null)[];
    /**
     * Coverage against the DECLARED driver set rather than against whatever the payload
     * happened to carry. `sources` drops falsy entries, so "no provenance" and "no figure" are
     * the same absence there -- a denominator taken from it would score a filer supplying three
     * drivers as well as one supplying twenty.
     *
     * `suppliedButUntraced` is the interesting one: the figure is on the page and nothing can
     * say where it came from (a derived EBITDA, typically).
     */
    drivers: {
      declared: number;
      supplied: number;
      traced: number;
      notSupplied: string[];
      suppliedButUntraced: string[];
    };
    asOf: string | null;
    basis: string;
  };
  quantitativeRisk: { total: number; everyInputTracedToAFiling: number; basis: string };
  marketData: { basis: string };
  note: string;
};

/**
 * One argument against one of the system's own SCORES (A4) -- not against the company.
 *
 * `riskFactors` describes the company; a counter-point disputes a score this system computed.
 * Keeping them separate is what stops the counter-case being a second list of risk factors.
 *
 * Every point that reaches here has had its `evidence.ref` checked SERVER-SIDE against the
 * material the model was shown: a ratio label, a quant measure label, a filing passage source,
 * or a headline index. A point citing anything else was discarded before render, however well
 * argued -- an instruction to cite only real evidence is not a control.
 */
export type CounterPoint = {
  id: string;
  /** A score key: "financial_strength" | "valuation" | "risk" | "momentum". */
  target: string;
  claim: string;
  evidence: { kind: "quant" | "ratio" | "filing" | "news"; ref: string };
  strength: "weak" | "moderate" | "strong";
};

export type AnalysisReport = {
  ticker: string;
  provenance: ReportProvenance;
  counterPoints: CounterPoint[];
  /**
   * Score keys the reviewer could not mount an evidence-backed case against. A feature, not a
   * fallback: a model asked to argue the other side will always produce something, so naming
   * what survived scrutiny is information and an invented objection is worse than none.
   */
  cannotChallenge: string[];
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

/* --- A6: filing comparison ---------------------------------------------------------------
 *
 * `available` is a SEPARATE field from whether any section changed, and the panel must keep
 * them separate too. An empty diff reads as a reassuring finding; "we could not fetch the
 * prior filing" is not a finding at all, and rendering both as an empty list would make every
 * outage look like good news.
 */

export type FilingDiffCounts = {
  added: number;
  removed: number;
  edited: number;
  moved: number;
  numbersOnly: number;
  sentencesNow: number;
  sentencesBefore: number;
};

export type FilingDiffEdit = {
  before: string;
  after: string;
  similarity: number;
};

export type FilingDiffSection = {
  key: string;
  title: string;
  /** "changed" | "added" | "removed" | "numbers only" | "reordered" | "unchanged" */
  status: string;
  counts: FilingDiffCounts;
  added: string[];
  removed: string[];
  edits: FilingDiffEdit[];
  /** The lists above are capped; true means there are more changes than are shown. */
  truncated: boolean;
  pairingSkipped: boolean;
};

export type FilingDiffSide = {
  filed: string;
  accession: string;
  url: string;
};

/** A point the summariser made. `quote` is the SERVER's copy of the passage, never the
 *  model's -- the model cites a passage id and does not write the text. */
export type FilingDiffPoint = {
  section: string;
  title: string;
  change: string;
  quote: string;
  note: string;
};

export type FilingDiffSummary = {
  headline: string;
  points: FilingDiffPoint[];
  proposed: number;
  discarded: number;
  withheld: number;
};

export type FilingDiffUnavailable = {
  ticker: string;
  form: string;
  available: false;
  reason: string;
  transient?: boolean;
  filingsFound: { filed: string; accession: string }[];
  sections: [];
  summary: null;
};

export type FilingDiffAvailable = {
  ticker: string;
  form: string;
  available: true;
  comparing: { new: FilingDiffSide; old: FilingDiffSide };
  sectionsCompared: number;
  sectionsChanged: number;
  sections: FilingDiffSection[];
  summary: FilingDiffSummary | null;
  summaryCovered?: string[];
  summaryOmitted?: string[];
};

export type FilingDiffResponse = FilingDiffAvailable | FilingDiffUnavailable;
