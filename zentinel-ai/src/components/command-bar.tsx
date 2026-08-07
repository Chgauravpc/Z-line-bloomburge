import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "@tanstack/react-router";
import { toast } from "sonner";
import { useUniverse } from "@/hooks/use-universe";
import { useWatchlist } from "@/hooks/use-watchlist";
import { Sparkles, Search, CornerDownLeft, Terminal } from "lucide-react";

const PLACEHOLDERS = [
  "AAPL",
  "WATCH NVDA",
  "FEED | HEAT | ECON | EARN | WORLD | NEWS | MSG | RISK",
  "Compare forward P/E and cash burn for top 5 European aerospace mid-caps",
  "Why did TSLA move today?",
];

const VERB_ROUTES: Record<string, string> = {
  UNI: "/",
  UNIVERSE: "/",
  OVERVIEW: "/",
  FEED: "/feed",
  HEAT: "/heatmap",
  HEATMAP: "/heatmap",
  ECON: "/econ",
  EARN: "/earnings",
  EARNINGS: "/earnings",
  WORLD: "/world",
  NEWS: "/news",
  MSG: "/messages",
  MESSAGES: "/messages",
  RISK: "/portfolio",
  PORTFOLIO: "/portfolio",
  SCREENER: "/screener",
};

type Command = { kind: "route"; to: string } | { kind: "watch"; symbol: string } | null;

function parseCommand(q: string): Command {
  const parts = q.trim().toUpperCase().split(/\s+/);
  if (parts.length === 0 || !parts[0]) return null;
  if (parts.length === 1 && VERB_ROUTES[parts[0]])
    return { kind: "route", to: VERB_ROUTES[parts[0]] };
  if (parts[0] === "WATCH" && parts[1]) return { kind: "watch", symbol: parts[1] };
  return null;
}

function detectIntent(q: string): "symbol" | "command" | "prompt" | "idle" {
  const t = q.trim();
  if (!t) return "idle";
  if (parseCommand(t)) return "command";
  const words = t.split(/\s+/);
  if (words.length <= 1 && /^[A-Za-z.-]{1,6}$/.test(t)) return "symbol";
  return "prompt";
}

export function CommandBar() {
  const [q, setQ] = useState("");
  const [focused, setFocused] = useState(false);
  const [placeholderIdx, setPlaceholderIdx] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);
  const navigate = useNavigate();
  const { data: universe } = useUniverse();
  const { toggle: toggleWatchlist } = useWatchlist();

  useEffect(() => {
    if (focused || q) return;
    const id = setInterval(() => setPlaceholderIdx((i) => (i + 1) % PLACEHOLDERS.length), 3800);
    return () => clearInterval(id);
  }, [focused, q]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key === "k") {
        e.preventDefault();
        inputRef.current?.focus();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const intent = detectIntent(q);
  const symbolMatches = useMemo(() => {
    if (!q || !universe) return [];
    const t = q.toUpperCase();
    return universe.filter((x) => x.t.startsWith(t) || x.n.toUpperCase().includes(t)).slice(0, 5);
  }, [q, universe]);

  const promptSuggestions = useMemo(() => {
    if (intent !== "prompt") return [];
    return [
      `Summarize context around "${q}"`,
      `Build a comparison table for "${q}"`,
      `Find catalysts matching "${q}"`,
    ];
  }, [q, intent]);

  const runCommand = (cmd: Exclude<Command, null>) => {
    if (cmd.kind === "route") {
      navigate({ to: cmd.to });
    } else {
      toggleWatchlist(cmd.symbol);
      toast.success(`${cmd.symbol} added to watchlist`);
    }
    setQ("");
    inputRef.current?.blur();
  };

  const submit = () => {
    const cmd = parseCommand(q);
    if (cmd) {
      runCommand(cmd);
      return;
    }
    if (intent === "symbol" && symbolMatches[0]) {
      navigate({ to: "/company/$symbol", params: { symbol: symbolMatches[0].t } });
      setQ("");
      inputRef.current?.blur();
    }
  };

  return (
    <div className="relative w-full max-w-2xl">
      <div
        className={`group flex h-10 items-center gap-2 rounded-lg border bg-background px-3 transition ${
          focused ? "border-primary/60 ring-2 ring-primary/15" : "border-border"
        }`}
      >
        <span className="flex shrink-0 items-center gap-1.5 text-muted-foreground">
          {intent === "prompt" ? (
            <Sparkles className="h-4 w-4 text-primary" />
          ) : intent === "command" ? (
            <Terminal className="h-4 w-4 text-primary" />
          ) : (
            <Search className="h-4 w-4" />
          )}
        </span>
        <input
          ref={inputRef}
          value={q}
          onChange={(e) => setQ(e.target.value)}
          onFocus={() => setFocused(true)}
          onBlur={() => setTimeout(() => setFocused(false), 120)}
          onKeyDown={(e) => e.key === "Enter" && submit()}
          placeholder={PLACEHOLDERS[placeholderIdx]}
          className="min-w-0 flex-1 bg-transparent text-sm text-foreground outline-none placeholder:text-muted-foreground/70"
        />
        <span
          className={`mono hidden shrink-0 rounded px-1.5 py-0.5 text-[10px] font-medium tracking-wide sm:inline-block ${
            intent === "prompt"
              ? "bg-primary/10 text-primary"
              : intent === "command"
                ? "bg-primary/10 text-primary"
                : intent === "symbol"
                  ? "bg-surface-2 text-foreground"
                  : "bg-surface text-muted-foreground"
          }`}
          title="Auto-detected input mode"
        >
          {intent === "prompt"
            ? "ASK"
            : intent === "command"
              ? "CMD"
              : intent === "symbol"
                ? "SYM"
                : "⌘K"}
        </span>
      </div>

      {focused && (q || promptSuggestions.length > 0 || symbolMatches.length > 0) && (
        <div className="absolute left-0 right-0 top-11 z-30 overflow-hidden rounded-lg border border-border bg-popover shadow-lg">
          {intent === "symbol" && symbolMatches.length > 0 && (
            <div>
              <div className="hairline-b px-3 py-1.5 text-[10px] font-semibold tracking-wider text-muted-foreground">
                SYMBOLS
              </div>
              {symbolMatches.map((s) => (
                <button
                  key={s.t}
                  onMouseDown={(e) => {
                    e.preventDefault();
                    navigate({ to: "/company/$symbol", params: { symbol: s.t } });
                    setQ("");
                  }}
                  className="flex w-full items-center justify-between px-3 py-2 text-left text-sm hover:bg-surface"
                >
                  <div className="flex items-center gap-3">
                    <span className="mono w-14 text-xs font-semibold text-foreground">{s.t}</span>
                    <span className="text-xs text-muted-foreground">{s.n}</span>
                  </div>
                  <span className="mono text-xs text-muted-foreground">{s.s}</span>
                </button>
              ))}
            </div>
          )}
          {intent === "command" && (
            <div className="hairline-b px-3 py-2 text-[11px] text-muted-foreground">
              Press <span className="mono text-foreground">Enter</span> to run — try
              <span className="mono text-foreground">
                {" "}
                FEED · HEAT · ECON · EARN · WORLD · NEWS · MSG · RISK · WATCH &lt;SYM&gt;
              </span>
            </div>
          )}
          {intent === "prompt" && (
            <div>
              <div className="hairline-b flex items-center gap-1.5 px-3 py-1.5 text-[10px] font-semibold tracking-wider text-muted-foreground">
                <Sparkles className="h-3 w-3 text-primary" /> AI ACTIONS
              </div>
              {promptSuggestions.map((s, i) => (
                <button
                  key={i}
                  onMouseDown={(e) => e.preventDefault()}
                  className="flex w-full items-center justify-between px-3 py-2 text-left text-sm hover:bg-surface"
                >
                  <span className="text-foreground">{s}</span>
                  <CornerDownLeft className="h-3.5 w-3.5 text-muted-foreground" />
                </button>
              ))}
            </div>
          )}
          <div className="hairline-t flex items-center justify-between bg-surface/50 px-3 py-1.5 text-[10px] text-muted-foreground">
            <span>Auto-detects symbol vs. command vs. natural language</span>
            <span className="mono">⌘K</span>
          </div>
        </div>
      )}
    </div>
  );
}
