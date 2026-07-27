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

export type FeedItem = {
  sym: string;
  p: number;
  bid: number;
  ask: number;
  chg: number;
  vol: number;
  bidAskSynthetic: boolean;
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
  ad: string;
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

export type OneTimeKeyIn = { keyId: string; publicKey: string };
export type OneTimeKeyOut = { keyId: string; publicKey: string };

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
