import { useMemo, useState } from "react";
import { fmtUSD, fmtNum } from "@/lib/format";
import { useUniverse } from "@/hooks/use-universe";
import { useQuoteStream } from "@/hooks/use-quote-stream";
import { useDemoOrders } from "@/hooks/use-demo-orders";
import type { DemoOrder } from "@/lib/repositories/demo-orders-repository";
import { toast } from "sonner";

/**
 * D6: reintroduces a component removed twice (git 924d2a3 and its recovery-undo) for being
 * "shaped like a broker" -- a deliberate call to bring it back, not a regression. Kept
 * explicitly a DEMO log, same as the original: this terminal has no order endpoint, executes
 * nothing, and a ticket logged here is never routed to any market. Only the storage location
 * changed -- server-side now (server/routers/demo_orders.py), for the same cross-device/
 * survives-clearing-data reason positions and the watchlist moved server-side too.
 */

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
  const { record } = useDemoOrders();
  const row = universe?.find((r) => r.t === symbol);
  const price = quotes[symbol]?.price ?? row?.p ?? 0;

  const est = useMemo(() => {
    const px = type === "LMT" && typeof limit === "number" ? limit : price;
    return px * qty;
  }, [price, qty, type, limit]);

  return (
    <section className="rounded-lg border border-hairline bg-card shadow-panel">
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
        {/* No order endpoint exists; a logged ticket is recorded only in the blotter. */}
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
            onClick={() => {
              record({
                symbol,
                side,
                qty,
                orderType: type,
                limitPrice: type === "LMT" && typeof limit === "number" ? limit : undefined,
                price,
              });
              toast.success(
                `Logged: ${side} ${qty} ${symbol} @ ${type === "LMT" && typeof limit === "number" ? `LMT ${fmtUSD(limit)}` : "MKT"}`,
                {
                  description:
                    "Demo ticket — recorded in the blotter. Nothing was routed to a broker.",
                },
              );
            }}
            className={`w-full rounded-md py-2.5 text-[13px] font-semibold tracking-wider transition ${
              side === "BUY"
                ? "bg-primary text-primary-foreground hover:opacity-90"
                : "bg-foreground text-background hover:opacity-90"
            }`}
          >
            Log demo ticket
          </button>
        </div>
      ) : (
        <Blotter />
      )}
    </section>
  );
}

function Blotter() {
  const { items: orders, clear } = useDemoOrders();

  if (orders.length === 0) {
    return (
      <div className="px-4 py-10 text-center">
        <p className="text-[12.5px] text-foreground">No demo tickets yet.</p>
        <p className="mx-auto mt-1 max-w-xs text-[11px] leading-relaxed text-muted-foreground">
          Tickets you log on the left appear here. This terminal routes nothing to a broker — the
          blotter is your own record.
        </p>
      </div>
    );
  }

  return (
    <div className="max-h-[420px] overflow-y-auto">
      <div className="flex items-center justify-between px-3 py-1.5">
        <span className="text-[10px] tracking-wider text-muted-foreground uppercase">
          Demo tickets
        </span>
        <button
          onClick={() => clear()}
          className="text-[10.5px] text-muted-foreground hover:text-down"
        >
          Clear
        </button>
      </div>
      <table className="w-full">
        <thead className="bg-surface/60 text-[10px] font-medium tracking-wider text-muted-foreground uppercase">
          <tr className="hairline-b">
            <th className="px-3 py-1.5 text-left font-medium">Time</th>
            <th className="px-3 py-1.5 text-left font-medium">Sym</th>
            <th className="px-3 py-1.5 text-left font-medium">Side</th>
            <th className="px-3 py-1.5 text-right font-medium">Qty</th>
            <th className="px-3 py-1.5 text-right font-medium">Px</th>
          </tr>
        </thead>
        <tbody className="mono text-[12px]">
          {orders.map((o: DemoOrder) => (
            <tr key={o.id} className="hairline-t hover:bg-surface">
              <td className="px-3 py-2 text-muted-foreground">
                {new Date(o.createdAt).toLocaleTimeString("en-US", { hour12: false })}
              </td>
              <td className="px-3 py-2 font-semibold">{o.symbol}</td>
              <td
                className={`px-3 py-2 font-semibold ${o.side === "BUY" ? "text-up" : "text-foreground"}`}
              >
                {o.side}
              </td>
              <td className="px-3 py-2 text-right">{fmtNum(o.qty, 0)}</td>
              <td className="px-3 py-2 text-right">
                {o.orderType === "LMT" && o.limitPrice
                  ? `LMT ${fmtNum(o.limitPrice)}`
                  : `MKT ${fmtNum(o.price)}`}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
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
