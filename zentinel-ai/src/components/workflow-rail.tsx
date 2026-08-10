import { Link, useRouterState } from "@tanstack/react-router";
import { useEffect, useMemo } from "react";
import { useProfile } from "@/hooks/use-profile";
import { useUniverse } from "@/hooks/use-universe";
import { resolveSurfaceRoute } from "@/lib/tabs";
import { workflowProgressStore, useWorkflowProgress } from "@/lib/workflow-progress";
import type { WorkflowStep } from "@/lib/repositories/profile-repository";

const COMPANY_ROUTE_PATTERN = /^\/company\/([^/]+)$/;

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
  const { data: universe } = useUniverse();
  const pathname = useRouterState({ select: (s) => s.location.pathname });

  // Re-validated on every read, not just on write (TRAP 8): a ticker that has left the universe
  // since it was stored must resolve to pending-with-a-reason, never a dead link. Until the
  // universe has loaded there is nothing to validate against yet, so the stored value is kept
  // rather than provisionally treated as invalid -- it will be re-checked the moment data
  // arrives, on this same render path.
  const subject = useMemo(() => {
    if (!progress.subject || !universe) return progress.subject;
    return universe.some((u) => u.t === progress.subject) ? progress.subject : null;
  }, [progress.subject, universe]);

  const resolved = useMemo(
    () => (workflow?.steps ?? []).map((step) => resolveStep(step, subject)),
    [workflow, subject],
  );

  // The subject slot is filled by an explicit act -- opening a company page -- never inferred
  // from what the user merely looked at (section 5.3). Watched centrally here rather than
  // threaded into company.$symbol.tsx, the same reasoning TRAP 3 gives for sub-plan E: one seam
  // beats a diff in a route file that the next new route forgets to repeat.
  useEffect(() => {
    const match = COMPANY_ROUTE_PATTERN.exec(pathname);
    const opened = match?.[1];
    if (opened && universe?.some((u) => u.t === opened)) {
      workflowProgressStore.setSubject(opened);
    }
  }, [pathname, universe]);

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
    <div className="hairline-b flex items-stretch overflow-x-auto bg-surface/70 px-3 py-1.5">
      <span className="mono shrink-0 self-center pr-3 text-[11px] font-medium tracking-wide text-muted-foreground/80">
        Steps for: {basis}
      </span>
      <div className="flex min-w-0 flex-1 items-stretch gap-1 overflow-x-auto">
        {resolved.map((step) => (
          <StepItem key={step.key} step={step} visited={progress.visited.includes(step.label)} />
        ))}
      </div>
      {subject ? (
        <button
          type="button"
          onClick={() => workflowProgressStore.setSubject(null)}
          title="Clear the name this workflow is carrying"
          className="mono shrink-0 self-center px-2 text-[11px] tracking-wide text-muted-foreground/70 hover:text-foreground"
        >
          Subject: {subject} &times;
        </button>
      ) : null}
      <button
        type="button"
        onClick={() => workflow.intent && workflowProgressStore.dismiss(workflow.intent)}
        className="mono ml-2 shrink-0 self-center px-2 text-[11px] tracking-wide text-muted-foreground/70 hover:text-foreground"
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
  /** Why this step can't be a link yet. Only meaningful when `pending` -- carried on the step
   * rather than hardcoded in the view, because the two pending causes have different reasons
   * and a message naming the wrong one is the panel-state lie section 2.1 warns about, just in
   * copy instead of a number. */
  pendingReason: string;
};

const ROUTE_PENDING_REASON = "Pick a name first";
// Reachable on purpose now: MODEL and ANALYSER dropped their tab but stayed real routes, resolved
// through lib/tabs.ts's ROUTES_WITHOUT_A_TAB fallback rather than landing here. This message is
// for the genuine gap -- a surface CANONICAL_SURFACES (backend) knows about that this build's
// resolveSurfaceRoute (frontend) does not, e.g. the backend deploying a new surface first
// (section 12) -- not for a surface deliberately removed on both sides at once.
const SURFACE_PENDING_REASON = "Not available in this build yet";

/**
 * Surface -> route+label is looked up via `lib/tabs.ts`'s `resolveSurfaceRoute`, never carried
 * by the server (TRAP 1) -- checks the visible tab strip first, then routes that lost their tab
 * but stayed real (MODEL, ANALYSER). A route step has no tab to resolve a label from, so it keeps
 * the server's own `label`, and its one named slot is filled from the carried,
 * universe-validated subject -- absent that, it is pending-with-a-reason rather than a dead
 * link, the one disabled-looking state the plan allows.
 */
function resolveStep(step: WorkflowStep, subject: string | null): ResolvedStep {
  if (step.surface) {
    const resolved = resolveSurfaceRoute(step.surface);
    return {
      key: step.surface,
      label: resolved?.label ?? step.surface.toUpperCase(),
      href: resolved?.to ?? null,
      why: step.why,
      pending: !resolved,
      pendingReason: SURFACE_PENDING_REASON,
    };
  }
  const href =
    step.route && step.slot && subject ? step.route.replace(`$${step.slot}`, subject) : null;
  return {
    key: step.route ?? step.label,
    label: step.label,
    href,
    why: step.why,
    pending: !href,
    pendingReason: ROUTE_PENDING_REASON,
  };
}

function StepItem({ step, visited }: { step: ResolvedStep; visited: boolean }) {
  const base =
    "mono hairline-r flex shrink-0 items-center gap-1.5 px-2.5 py-1 text-[11px] tracking-wide";

  if (step.pending || !step.href) {
    const reason = step.pendingReason.charAt(0).toLowerCase() + step.pendingReason.slice(1);
    return (
      <span className={`${base} text-muted-foreground/50`} title={step.pendingReason}>
        <Dot visited={false} />
        {step.label} · {reason}
      </span>
    );
  }

  return (
    <Link
      to={step.href}
      className={`${base} text-muted-foreground transition hover:bg-surface hover:text-foreground`}
      title={visited ? `${step.why} (visited)` : step.why}
    >
      <Dot visited={visited} />
      {step.label}
    </Link>
  );
}

function Dot({ visited }: { visited: boolean }) {
  return <span className={visited ? "text-primary" : "text-muted-foreground/40"}>&bull;</span>;
}
