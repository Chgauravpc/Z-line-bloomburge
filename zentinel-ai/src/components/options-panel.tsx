import { useEffect, useMemo, useState } from "react";
import { Calculator, AlertTriangle } from "lucide-react";
import { useOptionInputs, useOptionPrice } from "@/hooks/use-options";
import type { OptionKind, OptionStyle } from "@/lib/repositories/options-repository";
import { fmtNum } from "@/lib/format";
import { PanelError } from "@/components/panel-state";

const DEFAULT_DAYS = 90;

function isoInDays(days: number): string {
  const d = new Date();
  d.setDate(d.getDate() + days);
  return d.toISOString().slice(0, 10);
}

function pct(v: number | null | undefined, dp = 2): string {
  return v == null ? "—" : `${(v * 100).toFixed(dp)}%`;
}

function num(v: number | null | undefined, dp = 2): string {
  return v == null ? "—" : fmtNum(v, dp);
}

export function OptionsPanel({ symbol }: { symbol: string }) {
  const { data: inputs, isLoading, isError, error, refetch } = useOptionInputs(symbol);
  const priceMutation = useOptionPrice();

  const [strike, setStrike] = useState("");
  const [expiry, setExpiry] = useState(isoInDays(DEFAULT_DAYS));
  const [vol, setVol] = useState("");
  const [kind, setKind] = useState<OptionKind>("call");
  const [style, setStyle] = useState<OptionStyle>("european");
  const [marketPrice, setMarketPrice] = useState("");

  // Seed the strike at the money and the volatility from the shortest realised window that has
  // data. Both remain the user's to change — the point is to start somewhere defensible, not to
  // decide for them, which is why the chosen figure is labelled as an assumption in the output.
  useEffect(() => {
    if (inputs?.spot != null && strike === "") setStrike(inputs.spot.toFixed(2));
  }, [inputs?.spot, strike]);

  const suggestedVol = useMemo(() => {
    const windows = inputs?.realisedVolatility ?? {};
    for (const key of ["30d", "60d", "90d"]) {
      const v = windows[key];
      if (v != null) return { key, value: v };
    }
    return null;
  }, [inputs?.realisedVolatility]);

  useEffect(() => {
    if (suggestedVol && vol === "") setVol((suggestedVol.value * 100).toFixed(1));
  }, [suggestedVol, vol]);

  const result = priceMutation.data;
  const strikeNum = Number(strike);
  const volNum = Number(vol) / 100;
  const canPrice =
    inputs?.spot != null &&
    Number.isFinite(strikeNum) &&
    strikeNum > 0 &&
    Number.isFinite(volNum) &&
    volNum >= 0 &&
    Boolean(expiry);

  function submit() {
    if (!canPrice) return;
    const mp = Number(marketPrice);
    priceMutation.mutate({
      ticker: symbol,
      strike: strikeNum,
      expiry,
      volatility: volNum,
      kind,
      style,
      marketPrice: marketPrice.trim() !== "" && Number.isFinite(mp) && mp > 0 ? mp : undefined,
    });
  }

  if (isError) {
    return (
      <section className="rounded-lg border border-hairline bg-card shadow-panel">
        <PanelError error={error} onRetry={() => refetch()} compact />
      </section>
    );
  }

  return (
    <section className="rounded-lg border border-hairline bg-card shadow-panel">
      <div className="hairline-b flex items-center gap-2 px-4 py-3">
        <Calculator className="h-3.5 w-3.5 text-primary" />
        <h2 className="text-[13px] font-semibold text-foreground">Options Calculator</h2>
        <span className="mono ml-auto text-[10px] text-muted-foreground">
          {isLoading ? "loading…" : inputs?.spot != null ? `spot ${num(inputs.spot)}` : "no quote"}
        </span>
      </div>

      {inputs?.spot == null && !isLoading && (
        <div className="flex items-start gap-2 px-4 py-3 text-[11.5px] text-muted-foreground">
          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-down" />
          <p>
            {inputs?.spotSource ?? "No live quote for this ticker."} An option priced off a stale
            underlying is wrong in every greek, so nothing is shown rather than a figure that looks
            fine.
          </p>
        </div>
      )}

      {inputs?.spot != null && (
        <>
          <div className="grid grid-cols-2 gap-3 px-4 py-3">
            <Field label="Strike">
              <input
                value={strike}
                onChange={(e) => setStrike(e.target.value)}
                inputMode="decimal"
                className="mono w-full rounded-md border border-hairline bg-background px-2 py-1 text-[12px]"
              />
            </Field>
            <Field label="Expiry">
              <input
                type="date"
                value={expiry}
                onChange={(e) => setExpiry(e.target.value)}
                className="mono w-full rounded-md border border-hairline bg-background px-2 py-1 text-[12px]"
              />
            </Field>
            <Field label="Volatility %" hint="your assumption">
              <input
                value={vol}
                onChange={(e) => setVol(e.target.value)}
                inputMode="decimal"
                className="mono w-full rounded-md border border-primary/40 bg-background px-2 py-1 text-[12px]"
              />
            </Field>
            <Field label="Market price" hint="optional — solves implied vol">
              <input
                value={marketPrice}
                onChange={(e) => setMarketPrice(e.target.value)}
                inputMode="decimal"
                placeholder="—"
                className="mono w-full rounded-md border border-hairline bg-background px-2 py-1 text-[12px]"
              />
            </Field>
          </div>

          <div className="flex flex-wrap items-center gap-2 px-4 pb-3">
            <Toggle value={kind} onChange={setKind} options={["call", "put"]} />
            <Toggle value={style} onChange={setStyle} options={["european", "american"]} />
            <button
              onClick={submit}
              disabled={!canPrice || priceMutation.isPending}
              className="ml-auto rounded-md bg-primary px-3 py-1.5 text-[11.5px] font-semibold text-primary-foreground disabled:opacity-40"
            >
              {priceMutation.isPending ? "pricing…" : "Price"}
            </button>
          </div>

          {/* Realised volatility is what the stock HAS done. Offering the windows side by side,
              rather than one number, keeps the choice visible as a choice. */}
          <div className="hairline-t px-4 py-2.5">
            <div className="text-[10px] font-medium tracking-wider text-muted-foreground uppercase">
              Realised volatility — trailing, not a forecast
            </div>
            <div className="mt-1.5 flex flex-wrap gap-1.5">
              {Object.entries(inputs.realisedVolatility).map(([window, value]) => (
                <button
                  key={window}
                  disabled={value == null}
                  onClick={() => value != null && setVol((value * 100).toFixed(1))}
                  className="mono rounded border border-hairline px-2 py-1 text-[11px] text-muted-foreground hover:border-primary/40 hover:text-foreground disabled:opacity-40"
                >
                  {window} {value == null ? "n/a" : pct(value, 1)}
                </button>
              ))}
            </div>
          </div>

          {priceMutation.isError && (
            <div className="hairline-t px-4 py-3">
              <PanelError error={priceMutation.error} compact />
            </div>
          )}

          {result && (
            <div className="hairline-t px-4 py-3">
              <div className="flex flex-wrap items-baseline gap-x-6 gap-y-2">
                <div>
                  <div className="text-[10px] font-medium tracking-wider text-muted-foreground uppercase">
                    {result.kind} · {result.style}
                  </div>
                  <div className="mono text-[20px] font-semibold text-foreground">
                    {num(result.price)}
                  </div>
                </div>
                <Small label="Intrinsic" value={num(result.intrinsic)} />
                <Small label="Time value" value={num(result.timeValue)} />
                <Small label="Forward" value={num(result.forward)} />
                {result.counterpartPrice != null && (
                  <Small
                    label={result.kind === "call" ? "Put" : "Call"}
                    value={num(result.counterpartPrice)}
                  />
                )}
              </div>

              <div className="mono mt-3 grid grid-cols-5 gap-2 text-[11px]">
                <Greek label="Delta" value={num(result.greeks.delta, 4)} />
                <Greek label="Gamma" value={num(result.greeks.gamma, 5)} />
                <Greek label="Vega /1%" value={num(result.greeks.vegaPer1Pct, 4)} />
                <Greek label="Theta /day" value={num(result.greeks.thetaPerDay, 4)} />
                <Greek label="Rho /1%" value={num(result.greeks.rhoPer1Pct, 4)} />
              </div>

              {result.impliedVolatilityNote && (
                <div className="mt-3 rounded-md border border-hairline bg-background px-2.5 py-2 text-[11.5px]">
                  <span className="text-muted-foreground">Implied volatility: </span>
                  <span className="mono font-semibold text-foreground">
                    {result.impliedVolatility != null ? pct(result.impliedVolatility) : "none"}
                  </span>
                  <p className="mt-0.5 text-[11px] text-muted-foreground">
                    {result.impliedVolatilityNote}
                  </p>
                </div>
              )}

              {/* Which inputs were observed and which were chosen. This is the whole reason the
                  calculator lives in the terminal rather than in the modelling engine. */}
              <dl className="mt-3 space-y-1 text-[11px]">
                <Provenance label="Spot" value={num(result.spot)} source={result.spotSource} />
                <Provenance
                  label="Risk-free"
                  value={pct(result.riskFreeRate)}
                  source={result.riskFreeRateSource}
                />
                <Provenance
                  label="Dividend yield"
                  value={pct(result.dividendYield)}
                  source={result.dividendYieldSource}
                />
                <Provenance
                  label="Volatility"
                  value={pct(result.volatility)}
                  source={result.volatilitySource}
                  assumed
                />
                {result.putCallParityGap != null && (
                  <Provenance
                    label="Put-call parity"
                    value={result.putCallParityGap.toExponential(1)}
                    source="must read zero — a live check on the pair above"
                  />
                )}
              </dl>

              <p className="mt-2 text-[10.5px] leading-relaxed text-muted-foreground">
                {result.note}
              </p>
            </div>
          )}
        </>
      )}
    </section>
  );
}

function Field({
  label,
  hint,
  children,
}: {
  label: string;
  hint?: string;
  children: React.ReactNode;
}) {
  return (
    <label className="block">
      <span className="text-[10px] font-medium tracking-wider text-muted-foreground uppercase">
        {label}
        {hint && <span className="ml-1 normal-case opacity-70">({hint})</span>}
      </span>
      <div className="mt-1">{children}</div>
    </label>
  );
}

function Toggle<T extends string>({
  value,
  onChange,
  options,
}: {
  value: T;
  onChange: (v: T) => void;
  options: readonly T[];
}) {
  return (
    <div className="inline-flex overflow-hidden rounded-md border border-hairline">
      {options.map((o) => (
        <button
          key={o}
          onClick={() => onChange(o)}
          className={`px-2.5 py-1 text-[11px] capitalize transition ${
            value === o
              ? "bg-primary text-primary-foreground font-semibold"
              : "text-muted-foreground hover:text-foreground"
          }`}
        >
          {o}
        </button>
      ))}
    </div>
  );
}

function Small({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <div className="text-[10px] font-medium tracking-wider text-muted-foreground uppercase">
        {label}
      </div>
      <div className="mono text-[13px] font-semibold text-foreground">{value}</div>
    </div>
  );
}

function Greek({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded border border-hairline px-1.5 py-1">
      <div className="text-[9.5px] tracking-wider text-muted-foreground uppercase">{label}</div>
      <div className="text-[12px] font-semibold text-foreground">{value}</div>
    </div>
  );
}

function Provenance({
  label,
  value,
  source,
  assumed,
}: {
  label: string;
  value: string;
  source: string;
  assumed?: boolean;
}) {
  return (
    <div className="flex gap-2">
      <dt className="w-24 shrink-0 text-muted-foreground">{label}</dt>
      <dd className="flex-1">
        <span className={`mono font-semibold ${assumed ? "text-primary" : "text-foreground"}`}>
          {value}
        </span>
        <span className="ml-1.5 text-[10.5px] text-muted-foreground">{source}</span>
      </dd>
    </div>
  );
}
