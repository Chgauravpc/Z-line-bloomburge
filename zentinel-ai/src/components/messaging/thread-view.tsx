import { useEffect, useRef, useState } from "react";
import { CornerDownLeft, ShieldCheck } from "lucide-react";
import { useThread } from "@/hooks/use-messages";
import { VerifyBadge } from "./verify-badge";

export function ThreadView({ peer }: { peer: string | null }) {
  const { rows, loading, send, sendError } = useThread(peer);
  const [input, setInput] = useState("");
  const scrollRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    scrollRef.current?.scrollTo({ top: 99999, behavior: "smooth" });
  }, [rows]);

  const submit = async () => {
    if (!input.trim()) return;
    const text = input;
    // Cleared only on success -- a failed send (a blocked TOFU pin, a bad signature) leaves
    // the text in the box rather than discarding what the user typed.
    const ok = await send(text);
    if (ok) setInput("");
  };

  if (!peer) {
    return (
      <div className="flex flex-1 items-center justify-center text-[12px] text-muted-foreground">
        Select a contact to start a conversation.
      </div>
    );
  }

  return (
    <div className="flex flex-1 flex-col">
      <div className="hairline-b flex items-center justify-between px-4 py-2">
        <span className="text-[11px] font-medium">{peer}</span>
        <VerifyBadge peer={peer} />
      </div>
      <div ref={scrollRef} className="flex-1 space-y-2 overflow-y-auto p-4">
        {loading && rows.length === 0 && (
          <div className="text-center text-[11px] text-muted-foreground">Loading history…</div>
        )}
        {!loading && rows.length === 0 && (
          <div className="text-center text-[11px] text-muted-foreground">
            No messages yet — say hello.
          </div>
        )}
        {rows.map((m) => (
          <div
            key={`${m.serverMsgId}-${m.ts}`}
            className={`flex ${m.direction === "sent" ? "justify-end" : "justify-start"}`}
          >
            <div
              className={`max-w-[75%] rounded-lg px-3 py-2 text-[13px] leading-relaxed ${
                m.direction === "sent"
                  ? "bg-primary text-primary-foreground"
                  : "border border-hairline bg-background text-foreground"
              }`}
            >
              {m.text}
              <div
                className={`mono mt-1 text-[9.5px] ${m.direction === "sent" ? "text-primary-foreground/70" : "text-muted-foreground"}`}
              >
                {new Date(m.ts).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}
              </div>
            </div>
          </div>
        ))}
      </div>
      {sendError && (
        <div className="hairline-t bg-down/10 px-4 py-2 text-[11px] text-down">{sendError}</div>
      )}
      <div className="hairline-t flex items-center gap-2 p-3">
        <ShieldCheck className="h-3.5 w-3.5 shrink-0 text-up" />
        <input
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && submit()}
          placeholder={`Message ${peer}…`}
          className="flex-1 rounded-md border border-hairline bg-background px-3 py-2 text-[13px] outline-none focus:border-primary"
        />
        <button
          onClick={submit}
          className="inline-flex h-8 w-8 items-center justify-center rounded-md bg-primary text-primary-foreground"
          aria-label="Send"
        >
          <CornerDownLeft className="h-3.5 w-3.5" />
        </button>
      </div>
    </div>
  );
}
