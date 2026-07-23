export function sma(closes: number[], period: number): (number | null)[] {
  const out: (number | null)[] = new Array(closes.length).fill(null);
  let sum = 0;
  for (let i = 0; i < closes.length; i++) {
    sum += closes[i];
    if (i >= period) sum -= closes[i - period];
    if (i >= period - 1) out[i] = sum / period;
  }
  return out;
}

export function ema(closes: number[], period: number): (number | null)[] {
  const out: (number | null)[] = new Array(closes.length).fill(null);
  const k = 2 / (period + 1);
  let prev: number | null = null;
  for (let i = 0; i < closes.length; i++) {
    if (i === period - 1) {
      prev = closes.slice(0, period).reduce((a, b) => a + b, 0) / period;
      out[i] = prev;
    } else if (i >= period && prev !== null) {
      prev = closes[i] * k + prev * (1 - k);
      out[i] = prev;
    }
  }
  return out;
}

export type BollingerBand = { upper: number | null; mid: number | null; lower: number | null };

export function bollinger(closes: number[], period = 20, mult = 2): BollingerBand[] {
  const mid = sma(closes, period);
  return closes.map((_, i) => {
    const m = mid[i];
    if (m === null || i < period - 1) return { upper: null, mid: null, lower: null };
    const window = closes.slice(i - period + 1, i + 1);
    const variance = window.reduce((a, v) => a + (v - m) ** 2, 0) / period;
    const sd = Math.sqrt(variance);
    return { upper: m + sd * mult, mid: m, lower: m - sd * mult };
  });
}

export function rsi(closes: number[], period = 14): (number | null)[] {
  const out: (number | null)[] = new Array(closes.length).fill(null);
  if (closes.length < period + 1) return out;

  let avgGain = 0;
  let avgLoss = 0;
  for (let i = 1; i <= period; i++) {
    const delta = closes[i] - closes[i - 1];
    if (delta >= 0) avgGain += delta;
    else avgLoss -= delta;
  }
  avgGain /= period;
  avgLoss /= period;
  out[period] = avgLoss === 0 ? 100 : 100 - 100 / (1 + avgGain / avgLoss);

  for (let i = period + 1; i < closes.length; i++) {
    const delta = closes[i] - closes[i - 1];
    const gain = delta >= 0 ? delta : 0;
    const loss = delta < 0 ? -delta : 0;
    avgGain = (avgGain * (period - 1) + gain) / period;
    avgLoss = (avgLoss * (period - 1) + loss) / period;
    out[i] = avgLoss === 0 ? 100 : 100 - 100 / (1 + avgGain / avgLoss);
  }
  return out;
}

export type MacdPoint = { macd: number | null; signal: number | null; hist: number | null };

export function macd(closes: number[], fast = 12, slow = 26, signalPeriod = 9): MacdPoint[] {
  const emaFast = ema(closes, fast);
  const emaSlow = ema(closes, slow);
  const macdLine = closes.map((_, i) => {
    const f = emaFast[i];
    const s = emaSlow[i];
    return f !== null && s !== null ? f - s : null;
  });

  const firstValid = macdLine.findIndex((v) => v !== null);
  const signalOut: (number | null)[] = new Array(closes.length).fill(null);
  if (firstValid >= 0) {
    const segment = macdLine.slice(firstValid) as number[];
    const segSignal = ema(segment, signalPeriod);
    for (let i = 0; i < segSignal.length; i++) signalOut[firstValid + i] = segSignal[i];
  }

  return closes.map((_, i) => {
    const m = macdLine[i];
    const s = signalOut[i];
    return { macd: m, signal: s, hist: m !== null && s !== null ? m - s : null };
  });
}
