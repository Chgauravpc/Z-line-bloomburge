import { useEffect, useRef, useState } from "react";
import { Sparkles, X, CornerDownLeft } from "lucide-react";
import { useCopilot } from "@/hooks/use-copilot";
import { aiConsoleState, useAiConsoleOpen } from "@/lib/ai-console-state";
import type { CopilotTurn } from "@/lib/repositories/types";
import { Markdown } from "./markdown";

type Msg = { role: "user" | "ai"; text: string };

const SEED: Msg[] = [
  {
    role: "ai",
    text: "Z-Line Copilot is online. Ask me about live quotes, macro backdrop, or anything else on screen — I'll pull real data via tools rather than guess.",
  },
];

const SUGGESTIONS = [
  "What is the 10 year yield right now?",
  "Why did NVDA move today?",
  "What's the VIX and dollar index doing?",
];

export function AiConsole({ context }: { context?: string }) {
  const open = useAiConsoleOpen();
  const [messages, setMessages] = useState<Msg[]>(SEED);
  const [input, setInput] = useState("");
  const scrollRef = useRef<HTMLDivElement>(null);
  const panelRef = useRef<HTMLElement>(null);
  const copilot = useCopilot();

  useEffect(() => {
    scrollRef.current?.scrollTo({ top: 99999, behavior: "smooth" });
  }, [messages, copilot.isPending]);

  useEffect(() => {
    if (open) return;
    aiConsoleState.getTrigger()?.focus();
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        aiConsoleState.set(false);
        return;
      }
      if (e.key !== "Tab" || !panelRef.current) return;
      const focusable = panelRef.current.querySelectorAll<HTMLElement>(
        'a[href], button:not([disabled]), input:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
      );
      if (focusable.length === 0) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (e.shiftKey && document.activeElement === first) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault();
        first.focus();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open]);

  const send = (text: string) => {
    const q = text.trim();
    if (!q || copilot.isPending) return;

    // The backend takes prior turns and replays them to the model, so send the thread --
    // without it "why did it move?" arrives with nothing to resolve "it" against. The
    // opening SEED line is ours, not a turn, so it stays out.
    const history: CopilotTurn[] = messages
      .filter((m) => m !== SEED[0])
      .map((m) => ({ role: m.role === "ai" ? "assistant" : "user", content: m.text }));

    setMessages((m) => [...m, { role: "user", text: q }]);
    setInput("");
    copilot.mutate(
      { question: q, history, context },
      {
        onSuccess: (res) => setMessages((m) => [...m, { role: "ai", text: res.answer }]),
        onError: (err) =>
          setMessages((m) => [
            ...m,
            {
              role: "ai",
              text: `COPILOT ERROR: ${err instanceof Error ? err.message : "request failed"}`,
            },
          ]),
      },
    );
  };

  if (!open) return null;

  return (
    <>
      <div
        className="fixed inset-0 z-40 bg-background/40 backdrop-blur-[1px]"
        onClick={() => aiConsoleState.set(false)}
      />
      <aside
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-label="AI console"
        className="fixed top-0 right-0 z-50 flex h-screen w-full max-w-[380px] flex-col border-l border-hairline bg-card shadow-xl"
      >
        <div className="hairline-b flex h-12 shrink-0 items-center justify-between px-4">
          <div className="flex items-center gap-2">
            <span className="inline-flex h-6 w-6 items-center justify-center rounded-md bg-primary/10">
              <Sparkles className="h-3.5 w-3.5 text-primary" />
            </span>
            <div className="leading-tight">
              <div className="text-[13px] font-semibold text-foreground">AI Console</div>
              <div className="text-[10px] tracking-wider text-muted-foreground uppercase">
                Context · {context ?? "Dashboard"}
              </div>
            </div>
          </div>
          <button
            onClick={() => aiConsoleState.set(false)}
            className="rounded-md p-1 text-muted-foreground hover:bg-surface hover:text-foreground"
            aria-label="Close AI console"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div ref={scrollRef} className="flex-1 overflow-y-auto px-4 py-4">
          <div className="flex flex-col gap-3">
            {messages.map((m, i) => (
              <MessageBubble key={i} msg={m} />
            ))}
            {copilot.isPending && (
              <div className="flex items-center gap-1.5 text-[11px] text-muted-foreground">
                <Sparkles className="h-3 w-3 animate-pulse text-primary" /> thinking…
              </div>
            )}
          </div>
        </div>

        <div className="hairline-t shrink-0 px-3 py-2">
          <div className="mb-2 flex flex-wrap gap-1">
            {SUGGESTIONS.map((s) => (
              <button
                key={s}
                onClick={() => send(s)}
                className="rounded-md border border-hairline bg-background px-2 py-1 text-[10.5px] text-muted-foreground hover:border-primary/40 hover:text-foreground"
              >
                {s}
              </button>
            ))}
          </div>
          <div className="flex items-center gap-2 rounded-lg border border-border bg-background px-3 py-2">
            <Sparkles className="h-3.5 w-3.5 text-primary" />
            <input
              autoFocus
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && send(input)}
              placeholder="Ask about anything on screen…"
              className="flex-1 bg-transparent text-[13px] outline-none placeholder:text-muted-foreground/70"
            />
            <button
              onClick={() => send(input)}
              disabled={copilot.isPending}
              className="inline-flex h-6 w-6 items-center justify-center rounded-md bg-primary text-primary-foreground disabled:opacity-50"
              aria-label="Send"
            >
              <CornerDownLeft className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>
      </aside>
    </>
  );
}

function MessageBubble({ msg }: { msg: Msg }) {
  if (msg.role === "user") {
    return (
      <div className="self-end max-w-[85%] rounded-lg bg-primary px-3 py-2 text-[13px] text-primary-foreground">
        {msg.text}
      </div>
    );
  }
  return (
    <div className="max-w-[92%] space-y-2">
      <div className="flex items-center gap-1.5 text-[10px] font-semibold tracking-wider text-primary uppercase">
        <Sparkles className="h-3 w-3" /> Z-Line Copilot
      </div>
      <div className="rounded-lg border border-hairline bg-background px-3 py-2 text-[13px] leading-relaxed text-foreground">
        <Markdown>{msg.text}</Markdown>
      </div>
    </div>
  );
}
