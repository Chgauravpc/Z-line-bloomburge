import type { ReactNode } from "react";
import { useMemo } from "react";
import { useRouterState } from "@tanstack/react-router";
import { TopNav } from "./top-nav";
import { AiConsole } from "./ai-console";
import { TerminalSidebar } from "./terminal-sidebar";
import { FunctionKeyBar } from "./function-key-bar";
import { KeyboardShortcuts } from "./keyboard-shortcuts";
import { ContentErrorBoundary } from "./content-error-boundary";
import { useProfile } from "@/hooks/use-profile";
import { useUniverse } from "@/hooks/use-universe";
import { useWorkflowProgress } from "@/lib/workflow-progress";
import { resolveSurfaceRoute } from "@/lib/tabs";

/**
 * Sub-plan E (docs/plans/SEQUENTIAL-WORKFLOWS-PLAN.md section 5.5): tell the AI console which
 * step of a workflow the current page is, so a question asked mid-workflow arrives with the
 * user's own stated purpose attached.
 *
 * Composed here, not edited into any of the seventeen route files that pass `aiContext` --
 * TRAP 3. `AppShell` already receives `aiContext` and hands it to `AiConsole`, so this is one
 * seam rather than seventeen diffs the next new route would forget to repeat.
 *
 * Appends the step's own PURPOSE (its `why`), not an ordinal position. An earlier version said
 * "step 3 of 5" -- a positional fact, not a completion claim, so section 5.4's checklist (which
 * greps rail code for "N of 5") doesn't literally catch it, but it is fed to a model rather than
 * shown to a user, and "step 3 of 5" invites the same inference the rail is built to avoid: that
 * steps 1 and 2 were done. The step's purpose gives the model equally useful grounding with no
 * number to over-read.
 *
 * Returns `aiContext` unchanged whenever there is no workflow, the page is not one of its
 * steps, or the flag is off (`profile.workflow.steps` is already empty then -- section 12) --
 * which is what keeps a user with no intent, and every route today, byte-identical to before
 * this existed.
 */
function useAiContextWithWorkflowStep(aiContext: string | undefined): string | undefined {
  const { data: profile } = useProfile();
  const { data: universe } = useUniverse();
  const progress = useWorkflowProgress();
  const pathname = useRouterState({ select: (s) => s.location.pathname });
  const workflow = profile?.workflow;

  return useMemo(() => {
    if (!aiContext || !workflow || workflow.steps.length === 0) return aiContext;

    // Re-validated against the universe the same way the rail does (TRAP 8) -- a stale subject
    // must not resolve a route step's href here either.
    const subject =
      progress.subject && universe && !universe.some((u) => u.t === progress.subject)
        ? null
        : progress.subject;

    const index = workflow.steps.findIndex((step) => {
      if (step.surface) {
        const resolved = resolveSurfaceRoute(step.surface);
        return resolved
          ? pathname === resolved.to || pathname.startsWith(`${resolved.to}/`)
          : false;
      }
      if (!step.route || !step.slot || !subject) return false;
      const href = step.route.replace(`$${step.slot}`, subject);
      return pathname === href || pathname.startsWith(`${href}/`);
    });
    if (index === -1) return aiContext;

    const basis = workflow.label
      ? workflow.label.charAt(0).toLowerCase() + workflow.label.slice(1)
      : "";
    const purpose = workflow.steps[index].why;
    const onClause = purpose ? purpose.charAt(0).toLowerCase() + purpose.slice(1) : "";
    return onClause ? `${aiContext} · ${basis}, on: ${onClause}` : `${aiContext} · ${basis}`;
  }, [aiContext, workflow, pathname, progress.subject, universe]);
}

export function AppShell({ children, aiContext }: { children: ReactNode; aiContext?: string }) {
  const contextWithWorkflowStep = useAiContextWithWorkflowStep(aiContext);
  return (
    <div className="flex min-h-screen flex-col bg-background text-foreground">
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:fixed focus:top-2 focus:left-2 focus:z-50 focus:rounded-md focus:bg-primary focus:px-3 focus:py-2 focus:text-primary-foreground"
      >
        Skip to content
      </a>
      <TopNav />
      <div className="flex flex-1 overflow-hidden">
        <main id="main-content" className="flex-1 overflow-y-auto">
          <div className="mx-auto max-w-[1600px] px-4 py-5 lg:px-6">
            <ContentErrorBoundary>{children}</ContentErrorBoundary>
          </div>
        </main>
        <TerminalSidebar />
      </div>
      <FunctionKeyBar />
      <KeyboardShortcuts />
      <AiConsole context={contextWithWorkflowStep} />
    </div>
  );
}
