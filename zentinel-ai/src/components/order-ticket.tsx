import { useMemo, useState } from "react";
import { ORDERS, fmtUSD, fmtNum } from "@/lib/mock-data";
import { useUniverse } from "@/hooks/use-universe";
import { useQuoteStream } from "@/hooks/use-quote-stream";
import { toast } from "sonner";

type Side = "BUY" | "SELL";
type OrdType = "MKT" | "LMT";
type Tab = "ticket" | "blotter";

export function OrderTicket({ initialSymbol = "AAPL" }: { initialSymbol?: string }) {
  const [tab, setTab] = useState<Tab>("ticket");
  const [symbol, setSymbol] = useState(initialSymbol);
  const [side, setSide] = useState<Side>("BUY");
  const [qty, setQty] = useState(100);
  const [type, setType] = useState<OrdType>("MKT");
  const [limit, setLimit] = useState<number | "">("");

  const { data: universe } = useUniverse();
  const quotes = useQuoteStream();
  const row = universe?.find((r) => r.t === symbol);
  const price = quotes[symbol]?.price ?? row?.p ?? 0;

  const est = useMemo(() => {
    const px = type === "LMT" && typeof limit === "number" ? limit : price;
    return px * qty;
  }, [price, qty, type, limit]);

  return (
    <section className="rounded-lg border border-hairline bg-card">
      <div className="hairline-b flex items-center justify-between px-4 py-3">
        <div className="flex items-center gap-3">
          <h2 className="text-[13px] font-semibold text-foreground">Execution</h2>
          <div className="flex gap-1 rounded-md border border-hairline p-0.5 text-[10px] font-medium tracking-wider uppercase">
            <button
              onClick={() => setTab("ticket")}
              className={`rounded px-2 py-1 ${tab === "ticket" ? "bg-foreground text-background" : "text-muted-foreground"}`}
            >
              Ticket
            </button>
            <button
              onClick={() => setTab("blotter")}
              className={`rounded px-2 py-1 ${tab === "blotter" ? "bg-foreground text-background" : "text-muted-foreground"}`}
            >
              Blotter
            </button>
          </div>
        </div>
        {/* "Paper trading" implied a book was being kept. Nothing is: there is no order
            endpoint, and the blotter below is a fixed sample. */}
        <span className="mono text-[10.5px] text-muted-foreground">Demo ticket · not routed</span>
      </div>

      {tab === "ticket" ? (
        <div className="space-y-3 p-4">
          <div className="grid grid-cols-2 gap-2">
            {(["BUY", "SELL"] as Side[]).map((s) => (
              <button
                key={s}
                onClick={() => setSide(s)}
                className={`rounded-md border py-2 text-xs font-semibold tracking-wider transition ${
                  side === s
                    ? s === "BUY"
                      ? "border-primary bg-primary text-primary-foreground"
                      : "border-foreground bg-foreground text-background"
                    : "border-hairline text-muted-foreground hover:text-foreground"
                }`}
              >
                {s}
              </button>
            ))}
          </div>

          <Field label="Symbol">
            <select
              value={symbol}
              onChange={(e) => setSymbol(e.target.value)}
              className="mono w-full rounded-md border border-hairline bg-background px-3 py-2 text-[13px] font-semibold outline-none focus:border-primary"
            >
              {(universe ?? []).map((r) => (
                <option key={r.t} value={r.t}>
                  {r.t} — {r.n}
                </option>
              ))}
            </select>
          </Field>

          <div className="grid grid-cols-2 gap-2">
            <Field label="Quantity">
              <input
                type="number"
                value={qty}
                onChange={(e) => setQty(Math.max(1, Number(e.target.value) || 0))}
                className="mono w-full rounded-md border border-hairline bg-background px-3 py-2 text-[13px] outline-none focus:border-primary"
              />
            </Field>
            <Field label="Order Type">
              <div className="flex gap-1 rounded-md border border-hairline p-0.5">
                {(["MKT", "LMT"] as OrdType[]).map((t) => (
                  <button
                    key={t}
                    onClick={() => setType(t)}
                    className={`mono flex-1 rounded px-2 py-1.5 text-[11px] font-semibold ${
                      type === t ? "bg-foreground text-background" : "text-muted-foreground"
                    }`}
                  >
                    {t}
                  </button>
                ))}
              </div>
            </Field>
          </div>

          {type === "LMT" && (
            <Field label="Limit Price">
              <input
                type="number"
                value={limit}
                onChange={(e) => setLimit(e.target.value === "" ? "" : Number(e.target.value))}
                placeholder={price.toFixed(2)}
                className="mono w-full rounded-md border border-hairline bg-background px-3 py-2 text-[13px] outline-none focus:border-primary"
              />
            </Field>
          )}

          <div className="hairline-t space-y-1 pt-3 text-[12px]">
            <Row label="Last" value={fmtUSD(price)} />
            <Row label="Est. Cost" value={fmtUSD(est)} strong />
            <Row label="Commission" value="$0.00" muted />
          </div>

          <button
            onClick={() =>
              toast.success(
                `${side} ${qty} ${symbol} @ ${type === "LMT" && typeof limit === "number" ? `LMT ${fmtUSD(limit)}` : "MKT"}`,
                {
                  description:
                    "Demo ticket — nothing was sent to a broker and no position was recorded.",
                },
              )
            }
            className={`w-full rounded-md py-2.5 text-[13px] font-semibold tracking-wider transition ${
              side === "BUY"
                ? "bg-primary text-primary-foreground hover:opacity-90"
                : "bg-foreground text-background hover:opacity-90"
            }`}
          >
            Review Order
          </button>
        </div>
      ) : (
        <div className="max-h-[420px] overflow-y-auto">
          <table className="w-full">
            <thead className="bg-surface/60 text-[10px] font-medium tracking-wider text-muted-foreground uppercase">
              <tr className="hairline-b">
                <th className="px-3 py-1.5 text-left font-medium">ID</th>
                <th className="px-3 py-1.5 text-left font-medium">Sym</th>
                <th className="px-3 py-1.5 text-left font-medium">Side</th>
                <th className="px-3 py-1.5 text-right font-medium">Qty</th>
                <th className="px-3 py-1.5 text-right font-medium">Px</th>
                <th className="px-3 py-1.5 text-right font-medium">Status</th>
              </tr>
            </thead>
            <tbody className="mono text-[12px]">
              {ORDERS.map((o) => (
                <tr key={o.id} className="hairline-t hover:bg-surface">
                  <td className="px-3 py-2 text-muted-foreground">{o.id}</td>
                  <td className="px-3 py-2 font-semibold">{o.symbol}</td>
                  <td
                    className={`px-3 py-2 font-semibold ${o.side === "BUY" ? "text-up" : "text-foreground"}`}
                  >
                    {o.side}
                  </td>
                  <td className="px-3 py-2 text-right">{fmtNum(o.qty, 0)}</td>
                  <td className="px-3 py-2 text-right">
                    {o.type === "LMT" && o.limit ? `LMT ${fmtNum(o.limit)}` : "MKT"}
                  </td>
                  <td className="px-3 py-2 text-right">
                    <span
                      className={`rounded px-1.5 py-0.5 text-[10px] tracking-wider uppercase ${
                        o.status === "Filled"
                          ? "bg-primary/10 text-primary"
                          : o.status === "Open"
                            ? "bg-surface-2 text-foreground"
                            : "bg-surface text-muted-foreground"
                      }`}
                    >
                      {o.status}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <label className="block">
      <span className="mb-1 block text-[10px] font-medium tracking-wider text-muted-foreground uppercase">
        {label}
      </span>
      {children}
    </label>
  );
}

function Row({
  label,
  value,
  strong,
  muted,
}: {
  label: string;
  value: string;
  strong?: boolean;
  muted?: boolean;
}) {
  return (
    <div className="flex items-center justify-between">
      <span className="text-muted-foreground">{label}</span>
      <span
        className={`mono ${strong ? "text-foreground font-semibold" : muted ? "text-muted-foreground" : "text-foreground"}`}
      >
        {value}
      </span>
    </div>
  );
}
