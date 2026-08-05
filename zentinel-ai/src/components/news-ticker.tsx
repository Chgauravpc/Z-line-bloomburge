import { useMemo } from "react";
import { Link } from "@tanstack/react-router";
import { useNews } from "@/hooks/use-news";

export function NewsTicker() {
  const { data } = useNews();
  const items = useMemo(() => (data ?? []).slice(0, 20), [data]);

  if (items.length === 0) return null;

  return (
    <div className="hairline-b overflow-hidden bg-surface/40 py-1">
      <div className="flex w-max animate-[ticker-scroll_120s_linear_infinite] gap-8 hover:[animation-play-state:paused]">
        {[items, items].map((group, gi) => (
          <div key={gi} className="flex shrink-0 gap-8">
            {group.map((n, i) => (
              <Link
                key={`${gi}-${i}`}
                to="/news"
                className="mono flex shrink-0 items-center gap-2 text-[10.5px] whitespace-nowrap text-muted-foreground hover:text-foreground"
              >
                {n.tagTicker && (
                  <span className="font-semibold text-foreground">{n.tagTicker}</span>
                )}
                <span>{n.title}</span>
                <span className="text-muted-foreground/40">•</span>
              </Link>
            ))}
          </div>
        ))}
      </div>
    </div>
  );
}
