import { createFileRoute, useNavigate } from "@tanstack/react-router";
import type { ReactNode } from "react";
import { Sparkles, LineChart, MessageSquareText } from "lucide-react";
import { AppShell } from "@/components/app-shell";
import { aiConsoleState } from "@/lib/ai-console-state";

export const Route = createFileRoute("/ai-agents")({
  head: () => ({
    meta: [
      { title: "AI Agents · Z Terminal" },
      {
        name: "description",
        content: "Three different AI jobs in this terminal, and what each one actually does.",
      },
    ],
  }),
  component: AiAgentsPage,
});

/**
 * A pure navigation hub -- picks between three AI surfaces that already exist and stay exactly
 * as separate as CLAUDE.md's own rule already argues for (AI console vs modeling copilot,
 * "different jobs -- do not merge them"). Nothing here is merged: every card sends you to its
 * own existing page or opens the existing console panel. This tab exists because there was no
 * single place explaining that there even ARE three, and what each one is actually for.
 */
type Agent = {
  key: string;
  title: string;
  description: string;
  icon: ReactNode;
} & ({ to: "/model" | "/analysis" } | { openConsole: true });

const AGENTS: Agent[] = [
  {
    key: "model",
    title: "Finance Modeling Agent",
    to: "/model",
    icon: <LineChart className="h-5 w-5" />,
    description:
      "Collects the figures it needs through chat and returns a downloadable Excel workbook. Every derived cell is a live formula -- it never writes a number in for you.",
  },
  {
    key: "analysis",
    title: "AI Analyst Agent",
    to: "/analysis",
    icon: <Sparkles className="h-5 w-5" />,
    description:
      "Generates a risk/return report for one ticker, then narrates it in chat -- scores, scenarios, and what's actually driving them.",
  },
  {
    key: "copilot",
    title: "Z-Line Copilot",
    openConsole: true,
    icon: <MessageSquareText className="h-5 w-5" />,
    description:
      "Answers questions about whatever is on screen, anywhere in the terminal -- live quotes, macro, filings -- using real tools rather than a guess.",
  },
];

function AiAgentsPage() {
  const navigate = useNavigate();

  return (
    <AppShell aiContext="AI Agents">
      <div className="mb-5">
        <div className="text-[10px] font-semibold tracking-[0.2em] text-primary uppercase">
          AI Agents
        </div>
        <h1 className="mt-1 text-2xl font-semibold tracking-tight">Pick an agent</h1>
        <p className="mono mt-1 text-[11.5px] text-muted-foreground">
          Three different jobs, on purpose -- not one agent with three settings.
        </p>
      </div>

      <div className="grid gap-4 sm:grid-cols-3">
        {AGENTS.map((agent) => (
          <button
            key={agent.key}
            onClick={() =>
              "openConsole" in agent ? aiConsoleState.set(true) : navigate({ to: agent.to })
            }
            className="flex flex-col items-start gap-3 rounded-lg border border-hairline bg-card p-5 text-left transition hover:border-primary/40 hover:bg-surface"
          >
            <span className="text-primary">{agent.icon}</span>
            <div className="text-[14px] font-semibold text-foreground">{agent.title}</div>
            <p className="text-[11.5px] text-muted-foreground">{agent.description}</p>
          </button>
        ))}
      </div>
    </AppShell>
  );
}
