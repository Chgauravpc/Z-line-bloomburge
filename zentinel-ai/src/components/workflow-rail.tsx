import { Link, useRouterState } from "@tanstack/react-router";
import { useEffect, useMemo } from "react";
import { useProfile } from "@/hooks/use-profile";
import { TABS } from "@/lib/tabs";
import { workflowProgressStore, useWorkflowProgress } from "@/lib/workflow-progress";
import type { WorkflowStep } from "@/lib/repositories/profile-repository";

/**
 * A rail, not a wizard (docs/plans/SEQUENTIAL-WORKFLOWS-PLAN.md section 3). It suggests an order
 * of work for the user's stated intent and does three things on principle, not by omission:
 *
 * 1. Never disables, hides, restyles or reorders a tab outside the sequence. The other tabs are
 *    not "not part of your workflow" -- they are the terminal. This component does not touch
 *    `terminal-tabs.tsx` at all.
 * 2. Never gates a step on the one before it. Every step is a live link, always, except a
 *    parameterised route with no subject yet -- which renders pending-with-a-reason rather than
 *    a dead link, the one exception the plan allows.
 * 3. Never claims a step is complete. Steps are marked VISITED because a route was opened, which
 *    is all the terminal can actually observe -- never "done", never a percentage, never "N of
 *    5". See section 5.4.
 */
export function WorkflowRail() {
  const { data: profile } = useProfile();
  const workflow = profile?.workflow;
  const progress = useWorkflowProgress();
  const pathname = useRouterState({ select: (s) => s.location.pathname });

  const resolved = useMemo(
    () => (workflow?.steps ?? []).map((step) => resolveStep(step)),
    [workflow],
  );

  // Mark the step matching the current page visited, however the user got here -- the rail's
  // own link, a tab, an F-key, or a direct URL. Runs even while dismissed, so a workflow the
  // user comes back to still reflects pages already seen.
  useEffect(() => {
    for (const step of resolved) {
      if (step.href && (pathname === step.href || pathname.startsWith(`${step.href}/`))) {
        workflowProgressStore.visit(step.label);
      }
    }
  }, [pathname, resolved]);

  if (!workflow || workflow.steps.length === 0) return null;
  if (progress.dismissedIntent === workflow.intent) return null;

  const basis = workflow.label
    ? workflow.label.charAt(0).toLowerCase() + workflow.label.slice(1)
    : "";

  return (
    <div className="hairline-b flex items-stretch overflow-x-auto bg-surface/40 px-3 py-1">
      <span className="mono shrink-0 self-center pr-3 text-[10px] tracking-wide text-muted-foreground/60">
        Steps for: {basis}
      </span>
      <div className="flex min-w-0 flex-1 items-stretch gap-1 overflow-x-auto">
        {resolved.map((step) => (
          <StepItem key={step.key} step={step} visited={progress.visited.includes(step.label)} />
        ))}
      </div>
      <button
        type="button"
        onClick={() => workflow.intent && workflowProgressStore.dismiss(workflow.intent)}
        className="mono ml-2 shrink-0 self-center px-2 text-[10px] tracking-wide text-muted-foreground/60 hover:text-foreground"
      >
        DISMISS
      </button>
    </div>
  );
}

type ResolvedStep = {
  key: string;
  label: string;
  href: string | null;
  why: string;
  pending: boolean;
};

/**
 * Surface -> route+label is looked up in `lib/tabs.ts`, never carried by the server (TRAP 1).
 * A route step has no tab to resolve a label from, so it keeps the server's own `label`. Until
 * sub-plan C lands, a route step has no subject to fill its slot with and is always pending.
 */
function resolveStep(step: WorkflowStep): ResolvedStep {
  if (step.surface) {
    const tab = TABS.find((t) => t.surface === step.surface);
    return {
      key: step.surface,
      label: tab?.label ?? step.surface.toUpperCase(),
      href: tab?.to ?? null,
      why: step.why,
      pending: !tab,
    };
  }
  return {
    key: step.route ?? step.label,
    label: step.label,
    href: null,
    why: step.why,
    pending: true,
  };
}

function StepItem({ step, visited }: { step: ResolvedStep; visited: boolean }) {
  const base =
    "mono hairline-r flex shrink-0 items-center gap-1.5 px-2.5 py-1 text-[10px] tracking-wide";

  if (step.pending || !step.href) {
    return (
      <span className={`${base} text-muted-foreground/50`} title="Pick a name first">
        <Dot visited={false} />
        {step.label} · pick a name first
      </span>
    );
  }

  return (
    <Link
      to={step.href}
      className={`${base} text-muted-foreground transition hover:bg-surface hover:text-foreground`}
      title={step.why}
    >
      <Dot visited={visited} />
      {step.label}
    </Link>
  );
}

function Dot({ visited }: { visited: boolean }) {
  return <span className={visited ? "text-primary" : "text-muted-foreground/40"}>&bull;</span>;
}
