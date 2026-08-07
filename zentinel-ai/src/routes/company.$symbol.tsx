import { createFileRoute, Link } from "@tanstack/react-router";
import { AppShell } from "@/components/app-shell";
import { ChartPanel } from "@/components/chart-panel";
import { DepthLadder } from "@/components/depth-ladder";
import { SecPanel } from "@/components/sec-panel";
import { OptionsPanel } from "@/components/options-panel";
import { OrderTicket } from "@/components/order-ticket";
import { useUniverse } from "@/hooks/use-universe";
import { useQuoteStream } from "@/hooks/use-quote-stream";
import { useNews } from "@/hooks/use-news";
import { fmtNum } from "@/lib/format";
import { Sparkles, ExternalLink } from "lucide-react";

export const Route = createFileRoute("/company/$symbol")({
  head: ({ params }) => {
    const s = params.symbol.toUpperCase();
    return {
      meta: [
        { title: `${s} · Z Terminal` },
        {
          name: "description",
          content: `Chart, indicators, order-book depth, and SEC filings for ${s}.`,
        },
        { property: "og:title", content: `${s} · Z Terminal` },
        { property: "og:description", content: `Ticker detail for ${s}.` },
      ],
    };
  },
  component: CompanyPage,
});

function CompanyPage() {
  const { symbol } = Route.useParams();
  const sym = symbol.toUpperCase();
  const { data: universe } = useUniverse();
  const quotes = useQuoteStream();
  const { data: news } = useNews();

  const row = universe?.find((r) => r.t === sym);
  const price = quotes[sym]?.price ?? row?.p ?? null;
  const relevantNews = (news ?? []).filter((n) => n.tickers.includes(sym)).slice(0, 5);

  return (
    <AppShell aiContext={`${sym} · Ticker detail`}>
      <div className="mb-4 flex items-center gap-2 text-[11px] text-muted-foreground">
        <Link to="/" className="hover:text-foreground">
          Overview
        </Link>
        <span>/</span>
        <span className="mono text-foreground">{sym}</span>
      </div>

      <div className="mb-5 flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">{row?.n ?? sym}</h1>
          <p className="mono mt-1 text-[11.5px] text-muted-foreground">
            {sym} · {row?.s ?? "—"}
          </p>
        </div>
        <div className="flex gap-6">
          <Stat label="Mkt Cap" value={row?.mc != null ? `$${fmtNum(row.mc, 1)}B` : "—"} />
          <Stat label="P/E" value={row?.pe != null ? fmtNum(row.pe, 1) : "—"} />
          <Stat label="Beta" value={row?.beta != null ? fmtNum(row.beta, 2) : "—"} />
          <Stat
            label="52W Range"
            value={
              row?.lo52 != null && row?.hi52 != null
                ? `${fmtNum(row.lo52, 0)} — ${fmtNum(row.hi52, 0)}`
                : "—"
            }
          />
        </div>
      </div>

      <div className="grid grid-cols-12 gap-4">
        <div className="col-span-12 xl:col-span-8 flex flex-col gap-4">
          <ChartPanel symbol={sym} />
          <DepthLadder symbol={sym} price={price} />
          <SecPanel symbol={sym} />

          {relevantNews.length > 0 && (
            <section className="rounded-lg border border-hairline bg-card">
              <div className="hairline-b px-4 py-3">
                <h2 className="text-[13px] font-semibold">Related News</h2>
              </div>
              <ul className="divide-y divide-[color:var(--color-hairline)]">
                {relevantNews.map((n) => (
                  <li key={n.id} className="px-4 py-3">
                    {n.link ? (
                      <a
                        href={n.link}
                        target="_blank"
                        rel="noreferrer noopener"
                        className="inline-flex items-start gap-1 text-[13px] font-semibold text-foreground hover:text-primary"
                      >
                        {n.title}
                        <ExternalLink className="mt-0.5 h-2.5 w-2.5 shrink-0" />
                      </a>
                    ) : (
                      <span className="text-[13px] font-semibold text-foreground">{n.title}</span>
                    )}
                    {n.summary && (
                      <div className="mt-1 flex items-start gap-1.5">
                        <Sparkles className="mt-[3px] h-3 w-3 shrink-0 text-primary" />
                        <p className="text-[12px] text-muted-foreground">{n.summary}</p>
                      </div>
                    )}
                  </li>
                ))}
              </ul>
            </section>
          )}
        </div>

        <div className="col-span-12 xl:col-span-4 flex flex-col gap-4">
          {/* D6: reintroduced deliberately (see order-ticket.tsx's own docstring for why this
              is not a regression of the two prior removals) -- server-backed now, same spot. */}
          <OrderTicket initialSymbol={sym} />
          {/* Beside the live quote on purpose: an option reprices every tick, and the whole
              reason this is here rather than in the modelling engine is that the spot has to be
              current. See issue #50. */}
          <OptionsPanel symbol={sym} />
        </div>
      </div>
    </AppShell>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <div className="text-[10px] font-medium tracking-wider text-muted-foreground uppercase">
        {label}
      </div>
      <div className="mono mt-0.5 text-[15px] font-semibold text-foreground">{value}</div>
    </div>
  );
}
