import { useMemo, useState } from "react";
import { useNews } from "@/hooks/use-news";
import { useUniverse } from "@/hooks/use-universe";
import { Newspaper, ExternalLink } from "lucide-react";
import { PanelLoading, PanelError } from "@/components/panel-state";

export function NewsFeed({
  compact = false,
  sector = "All",
}: {
  compact?: boolean;
  sector?: string;
}) {
  const { data, isLoading, isError, error, refetch } = useNews();
  const { data: universe } = useUniverse();
  const [showSummary, setShowSummary] = useState(true);

  // Headlines carry tickers, not a sector, so map ticker -> sector through the universe and
  // keep a headline when any ticker it is tagged with belongs to the chosen sector. Wire
  // headlines with no ticker fall out of a specific-sector view, which is the intent.
  const sectorByTicker = useMemo(() => {
    const m = new Map<string, string>();
    for (const r of universe ?? []) m.set(r.t, r.s);
    return m;
  }, [universe]);

  const base = compact ? (data ?? []).slice(0, 8) : data;
  const rows =
    base && sector !== "All"
      ? base.filter((n) => {
          const tags = n.tagTicker ? [...n.tickers, n.tagTicker] : n.tickers;
          return tags.some((t) => sectorByTicker.get(t) === sector);
        })
      : base;

  return (
    <section className="rounded-lg border border-hairline bg-card shadow-panel">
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

      {isLoading && <PanelLoading label="Loading news…" />}
      {isError && <PanelError error={error} onRetry={() => refetch()} />}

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
                  {n.link ? (
                    <a
                      href={n.link}
                      target="_blank"
                      rel="noreferrer noopener"
                      className="inline-flex items-start gap-1 text-[13px] font-semibold leading-snug text-foreground hover:text-primary"
                    >
                      {n.title}
                      <ExternalLink className="mt-0.5 h-2.5 w-2.5 shrink-0" />
                    </a>
                  ) : (
                    <span className="text-[13px] font-semibold leading-snug text-foreground">
                      {n.title}
                    </span>
                  )}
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
