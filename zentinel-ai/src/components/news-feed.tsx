import { useState } from "react";
import { useNews } from "@/hooks/use-news";
import { Newspaper, ExternalLink } from "lucide-react";

export function NewsFeed({ compact = false }: { compact?: boolean }) {
  const { data, isLoading, isError } = useNews();
  const [showSummary, setShowSummary] = useState(true);
  const rows = compact ? (data ?? []).slice(0, 8) : data;

  return (
    <section className="rounded-lg border border-hairline bg-card">
      <div className="hairline-b flex items-center justify-between px-4 py-3">
        <div className="flex items-center gap-2">
          <Newspaper className="h-3.5 w-3.5 text-muted-foreground" />
          <h2 className="text-[13px] font-semibold text-foreground">News</h2>
          <span className="text-[10.5px] text-muted-foreground">
            · wire + SEC filings, tagged to your universe
          </span>
        </div>
        <div className="flex items-center gap-1 rounded-md border border-hairline p-0.5 text-[10px] font-medium tracking-wider uppercase">
          <button
            onClick={() => setShowSummary(true)}
            className={`rounded px-2 py-1 transition ${showSummary ? "bg-primary/10 text-primary" : "text-muted-foreground hover:text-foreground"}`}
          >
            Summary
          </button>
          <button
            onClick={() => setShowSummary(false)}
            className={`rounded px-2 py-1 transition ${!showSummary ? "bg-foreground text-background" : "text-muted-foreground hover:text-foreground"}`}
          >
            Headlines
          </button>
        </div>
      </div>

      {isLoading && (
        <div className="px-4 py-8 text-center text-[12px] text-muted-foreground">Loading news…</div>
      )}
      {isError && (
        <div className="px-4 py-8 text-center text-[12px] text-destructive">
          Couldn't reach the market data backend.
        </div>
      )}

      {rows && (
        <ul className="divide-y divide-[color:var(--color-hairline)]">
          {rows.map((n) => (
            <li key={n.id} className="px-4 py-3 transition hover:bg-surface">
              <div className="flex items-start gap-3">
                {n.tagTicker && (
                  <span className="mono mt-0.5 shrink-0 rounded border border-hairline px-1.5 py-0.5 text-[9.5px] tracking-wider text-muted-foreground uppercase">
                    {n.tagTicker}
                  </span>
                )}
                <div className="min-w-0 flex-1">
                  <a
                    href={n.link ?? undefined}
                    target={n.link ? "_blank" : undefined}
                    rel="noreferrer"
                    className="inline-flex items-start gap-1 text-[13px] font-semibold leading-snug text-foreground hover:text-primary"
                  >
                    {n.title}
                    {n.link && <ExternalLink className="mt-0.5 h-2.5 w-2.5 shrink-0" />}
                  </a>
                  {showSummary && n.summary && (
                    <p className="mt-1 text-[12px] leading-relaxed text-muted-foreground">
                      {n.summary}
                    </p>
                  )}
                  <div className="mt-1.5 flex items-center gap-2 text-[10.5px] text-muted-foreground">
                    <span>{n.source}</span>
                    {n.pubDate && (
                      <>
                        <span>·</span>
                        <span>{new Date(n.pubDate).toLocaleString()}</span>
                      </>
                    )}
                    {n.tickers.length > 0 && (
                      <>
                        <span>·</span>
                        <span className="mono flex gap-1">
                          {n.tickers.slice(0, 5).map((s) => (
                            <span
                              key={s}
                              className="rounded bg-surface px-1 py-0.5 text-[10px] text-foreground"
                            >
                              {s}
                            </span>
                          ))}
                        </span>
                      </>
                    )}
                  </div>
                </div>
              </div>
            </li>
          ))}
          {rows.length === 0 && (
            <li className="px-4 py-8 text-center text-[12px] text-muted-foreground">
              No news yet.
            </li>
          )}
        </ul>
      )}
    </section>
  );
}
