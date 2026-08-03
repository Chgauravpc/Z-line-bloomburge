import { createFileRoute } from "@tanstack/react-router";
import { useCallback, useEffect, useRef, useState } from "react";
import { Download, FileSpreadsheet, Paperclip, Sparkles, Table2, Upload, X } from "lucide-react";
import { AppShell } from "@/components/app-shell";
import { Markdown } from "@/components/markdown";
import { useModelChat, useModelUpload } from "@/hooks/use-model-copilot";
import type { ModelChatTurn, ModelDownload } from "@/lib/repositories/types";

export const Route = createFileRoute("/model")({
  head: () => ({
    meta: [
      { title: "Modeling · Z Terminal" },
      {
        name: "description",
        content:
          "Build auditable Excel financial models — comps, precedents, DCF, LBO, merger, SOTP, debt schedules and ratio analysis — where every derived cell is a live formula.",
      },
      { property: "og:title", content: "Modeling · Z Terminal" },
      {
        property: "og:description",
        content: "Formula-driven financial model builder for the Z Terminal.",
      },
    ],
  }),
  component: ModelPage,
});

const MAX_TURNS = 10;

const SUGGESTIONS = [
  "Build a three-statement model for NSC from its SEC filings — ask me for the expense lines.",
  "Build an income statement from these figures and reconcile it to EBITDA.",
  "Build a comps table for NSC against its rail peers.",
  "Run comparable companies for AAPL — suggest the peer set first.",
  "Build a DCF for NSC using its SEC financials — ask me for the assumptions.",
  "Build a debt schedule: a revolver, a term loan and senior notes, with a cash sweep.",
  "Run a ratio analysis for KO — margins, returns, leverage and working capital.",
  "Model an LBO: 10x entry on 250 of EBITDA, five-year hold, and show me the returns.",
  "Build a DCF for KO and derive the WACC from CAPM rather than assuming one.",
  "Build a precedent transactions table — I'll give you the deals and their sources.",
  "Is this merger accretive? Half cash half stock — I'll give you both sides' numbers.",
  "Sum-of-the-parts for a utility: regulated on 11x, renewables on 14x.",
  "How much more can we borrow at 4.0x leverage and 3.0x coverage before we trip a covenant?",
  "Build a 13-week cash flow — I'll give you the weekly receipts and disbursements.",
  "Budget variance for Q3: actual against budget by department, flag what's unfavourable.",
];

type Turn = ModelChatTurn & { download?: ModelDownload };

type Attachment = {
  token: string;
  filename: string;
  summary: string;
};

function ModelPage() {
  const [turns, setTurns] = useState<Turn[]>([]);
  const [input, setInput] = useState("");
  const [attachment, setAttachment] = useState<Attachment | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [dragging, setDragging] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);
  const threadRef = useRef<HTMLDivElement>(null);

  const chat = useModelChat();
  const upload = useModelUpload();

  useEffect(() => {
    threadRef.current?.scrollTo({ top: 99999, behavior: "smooth" });
  }, [turns, chat.isPending]);

  const attach = useCallback(
    (file: File) => {
      setNotice(null);
      upload.mutate(file, {
        onSuccess: (res) => {
          if (res.error || !res.uploadToken) {
            setNotice(res.error ?? "That file could not be read.");
            return;
          }
          setAttachment({
            token: res.uploadToken,
            filename: res.filename ?? file.name,
            summary: res.summary ?? "",
          });
        },
        onError: (err) => setNotice(err instanceof Error ? err.message : "Upload failed."),
      });
    },
    [upload],
  );

  const send = (text: string) => {
    const question = text.trim();
    if (!question || chat.isPending) return;
    // Send prior turns only; the server appends this question itself.
    const history: ModelChatTurn[] = turns
      .slice(-MAX_TURNS * 2)
      .map(({ role, content }) => ({ role, content }));

    setTurns((t) => [...t, { role: "user", content: question }]);
    setInput("");
    chat.mutate(
      { question, history, uploadToken: attachment?.token },
      {
        onSuccess: (res) =>
          setTurns((t) => [
            ...t,
            { role: "assistant", content: res.answer, download: res.download },
          ]),
        onError: (err) =>
          setTurns((t) => [
            ...t,
            {
              role: "assistant",
              content: `MODELING ERROR: ${err instanceof Error ? err.message : "request failed"}`,
            },
          ]),
      },
    );
  };

  const onDrop = (e: React.DragEvent) => {
    e.preventDefault();
    setDragging(false);
    const file = e.dataTransfer.files?.[0];
    if (file) attach(file);
  };

  return (
    <AppShell aiContext="Modeling · Excel builder">
      <div
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={onDrop}
        className="relative"
      >
        {dragging && (
          <div className="pointer-events-none absolute inset-0 z-20 flex items-center justify-center rounded-lg border-2 border-dashed border-primary bg-primary/10">
            <div className="flex items-center gap-2 text-[13px] font-semibold text-primary">
              <Upload className="h-4 w-4" /> Drop an .xlsx or .csv to use as inputs
            </div>
          </div>
        )}

        <div className="mb-5">
          <div className="text-[10px] font-semibold tracking-[0.2em] text-primary uppercase">
            Modeling Copilot
          </div>
          <h1 className="mt-1 text-2xl font-semibold tracking-tight">
            Formula-driven Excel models
          </h1>
          <p className="mono mt-1 text-[11.5px] text-muted-foreground">
            Statements · Comps · Precedents · DCF · LBO · Merger · SOTP · Debt schedule · Ratios ·
            Credit capacity · 13-week cash · Variance · Real Estate · FX Hedge · Bond Pricing ·
            Portfolio VaR
          </p>
        </div>

        <section className="mb-4 rounded-lg border border-hairline bg-card p-3">
          <div className="flex items-start gap-2 text-[11.5px] leading-relaxed text-muted-foreground">
            <Table2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-primary" />
            <p>
              Nineteen auditable outputs: the{" "}
              <span className="text-foreground">three statements</span> (linked, with a balance
              check that must read zero), an <span className="text-foreground">IB comps table</span>
              , a <span className="text-foreground">DCF</span>, a{" "}
              <span className="text-foreground">debt schedule</span> with a cash sweep, a{" "}
              <span className="text-foreground">ratio analysis</span>, an{" "}
              <span className="text-foreground">LBO</span>,{" "}
              <span className="text-foreground">precedent transactions</span>, a{" "}
              <span className="text-foreground">merger model</span>, a{" "}
              <span className="text-foreground">sum-of-the-parts</span>,{" "}
              <span className="text-foreground">debt capacity</span> against your covenants, a{" "}
              <span className="text-foreground">13-week cash flow</span>, a{" "}
              <span className="text-foreground">budget variance</span>, a{" "}
              <span className="text-foreground">real estate pro forma</span>, an{" "}
              <span className="text-foreground">FX hedge analysis</span>, a{" "}
              <span className="text-foreground">bond pricing model</span>, and a{" "}
              <span className="text-foreground">portfolio value-at-risk analysis</span>. Every
              derived cell — EV,
              EBITDA, each multiple, discount factors, interest, every ratio — is a live Excel
              formula over sourced figures, and each driver traces to its SEC filing on a Sources
              sheet. The copilot never writes a computed number and never invents one; a figure a
              filing does not provide reads n/m rather than zero. For live prices, news, or general
              market questions, use the AI Console (⌘/Ctrl-J).
            </p>
          </div>
        </section>

        <section className="flex h-[540px] flex-col overflow-hidden rounded-lg border border-hairline bg-card">
          <div ref={threadRef} className="flex-1 overflow-y-auto px-4 py-4">
            {turns.length === 0 ? (
              <EmptyState onPick={send} />
            ) : (
              <div className="flex flex-col gap-4">
                {turns.map((t, i) => (
                  <TurnBubble key={i} turn={t} />
                ))}
              </div>
            )}
            {chat.isPending && (
              <div className="mt-3 flex items-center gap-1.5 text-[11px] text-muted-foreground">
                <Sparkles className="h-3 w-3 animate-pulse text-primary" /> working…
              </div>
            )}
          </div>

          <div className="hairline-t shrink-0 px-3 py-2">
            {notice && (
              <div className="mb-2 rounded-md border border-down/40 bg-down/5 px-2 py-1.5 text-[11px] text-down">
                {notice}
              </div>
            )}
            {attachment && (
              <div className="mb-2 flex items-center gap-2 rounded-md border border-hairline bg-background px-2 py-1.5 text-[11px]">
                <FileSpreadsheet className="h-3.5 w-3.5 shrink-0 text-primary" />
                <span className="mono truncate text-foreground">{attachment.filename}</span>
                <span className="truncate text-muted-foreground">{attachment.summary}</span>
                <button
                  onClick={() => setAttachment(null)}
                  className="ml-auto rounded p-0.5 text-muted-foreground hover:text-foreground"
                  aria-label="Remove attachment"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              </div>
            )}

            <div className="flex items-end gap-2 rounded-lg border border-border bg-background px-3 py-2">
              <input
                ref={fileRef}
                type="file"
                accept=".xlsx,.csv"
                className="hidden"
                onChange={(e) => {
                  const file = e.target.files?.[0];
                  if (file) attach(file);
                  e.target.value = "";
                }}
              />
              <button
                onClick={() => fileRef.current?.click()}
                disabled={upload.isPending}
                title="Attach an .xlsx or .csv"
                className="mb-0.5 rounded-md p-1 text-muted-foreground hover:bg-surface hover:text-foreground disabled:opacity-50"
                aria-label="Attach a file"
              >
                <Paperclip className="h-4 w-4" />
              </button>
              <textarea
                rows={2}
                value={input}
                onChange={(e) => setInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !e.shiftKey) {
                    e.preventDefault();
                    send(input);
                  }
                }}
                placeholder="Describe the model you want, or drag in a spreadsheet…"
                className="flex-1 resize-none bg-transparent text-[13px] outline-none placeholder:text-muted-foreground/70"
              />
              <button
                onClick={() => send(input)}
                disabled={chat.isPending}
                className="mb-0.5 rounded-md bg-primary px-3 py-1 text-[11px] font-semibold text-primary-foreground disabled:opacity-50"
              >
                BUILD
              </button>
            </div>
            <div className="mono mt-1.5 text-[10px] text-muted-foreground">
              {upload.isPending
                ? "reading file…"
                : "Enter to send · Shift+Enter for a new line · .xlsx / .csv up to 2MB"}
            </div>
          </div>
        </section>
      </div>
    </AppShell>
  );
}

function EmptyState({ onPick }: { onPick: (q: string) => void }) {
  return (
    <div className="text-[12px] text-muted-foreground">
      <div className="mb-3">
        Tell the copilot what to build. It will ask you for any figure or assumption it does not
        have.
      </div>
      <div className="flex flex-col gap-1.5">
        {SUGGESTIONS.map((s) => (
          <button
            key={s}
            onClick={() => onPick(s)}
            className="rounded-md border border-hairline bg-background px-2.5 py-2 text-left text-[11.5px] hover:border-primary/40 hover:text-foreground"
          >
            {s}
          </button>
        ))}
      </div>
    </div>
  );
}

function TurnBubble({ turn }: { turn: Turn }) {
  if (turn.role === "user") {
    return (
      <div className="max-w-[85%] self-end rounded-lg bg-primary px-3 py-2 text-[13px] whitespace-pre-wrap text-primary-foreground">
        {turn.content}
      </div>
    );
  }
  return (
    <div className="max-w-[92%] space-y-2">
      <div className="flex items-center gap-1.5 text-[10px] font-semibold tracking-wider text-primary uppercase">
        <Sparkles className="h-3 w-3" /> Modeling Copilot
      </div>
      <div className="rounded-lg border border-hairline bg-background px-3 py-2 text-[13px] leading-relaxed text-foreground">
        <Markdown>{turn.content}</Markdown>
      </div>
      {turn.download && (
        <a
          href={turn.download.url}
          download={turn.download.filename}
          className="inline-flex items-center gap-2 rounded-md border border-primary/40 bg-primary/5 px-3 py-2 text-[12px] font-semibold text-primary hover:bg-primary/10"
        >
          <Download className="h-3.5 w-3.5" />
          {turn.download.filename}
        </a>
      )}
    </div>
  );
}
