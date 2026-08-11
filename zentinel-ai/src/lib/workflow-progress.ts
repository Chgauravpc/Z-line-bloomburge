import { useSyncExternalStore } from "react";

/**
 * Progress through the sequential-workflow rail (docs/plans/SEQUENTIAL-WORKFLOWS-PLAN.md,
 * section 10.4) -- a fact about THIS browser, like tab-order.ts and first-run.ts, and for the
 * same reason: it must work for an anonymous visitor, and a profile-server round trip is not
 * warranted for "which step have you looked at."
 *
 * No migration, no table -- P0-a. `zlcg.db` cannot be rebuilt; this can be cleared by clearing
 * the browser and nothing is lost that matters, because a workflow is a suggestion, not a record.
 *
 * `visited` holds each step's RESOLVED display label (the tab's own label, or a route step's
 * server-supplied one) rather than a surface key, because the terminal can only observe that a
 * page was opened -- never that the work behind it was done. See section 5.4: no checkmark, no
 * percentage, no "N of 5" is ever built on top of this, only the word "visited".
 *
 * Deliberately GLOBAL, not scoped per intent the way `dismissedIntent` is (TRAP 8 only requires
 * that of dismissal). "A route was opened" is a fact about this browser, true regardless of
 * which workflow you view it through -- opening MODEL under `value_a_company` and then switching
 * to `find_ideas` (which also has a MODEL step) means MODEL really has been opened, so it shows
 * visited under both. Section 10.4's shape is `visited: string[]`, not a per-intent structure,
 * and inventing one here would be exactly the shape section 10 warns against inventing.
 */
export type WorkflowProgress = {
  dismissedIntent: string | null;
  subject: string | null;
  visited: string[];
};

const STORAGE_KEY = "zt-workflow-progress";

const EMPTY: WorkflowProgress = { dismissedIntent: null, subject: null, visited: [] };

function readStored(): WorkflowProgress {
  if (typeof window === "undefined") return EMPTY;
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return EMPTY;
    const parsed = JSON.parse(raw);
    if (
      !parsed ||
      typeof parsed !== "object" ||
      (parsed.dismissedIntent !== null && typeof parsed.dismissedIntent !== "string") ||
      (parsed.subject !== null && typeof parsed.subject !== "string") ||
      !Array.isArray(parsed.visited)
    ) {
      return EMPTY;
    }
    return {
      dismissedIntent: parsed.dismissedIntent ?? null,
      subject: parsed.subject ?? null,
      visited: parsed.visited.filter((v: unknown): v is string => typeof v === "string"),
    };
  } catch {
    // A corrupt value must not take the header down -- clear to empty rather than throw.
    return EMPTY;
  }
}

class WorkflowProgressStore {
  private state = readStored();
  private listeners = new Set<() => void>();

  private persist() {
    if (typeof window !== "undefined") {
      try {
        window.localStorage.setItem(STORAGE_KEY, JSON.stringify(this.state));
      } catch {
        // A blocked or full localStorage must not take the rail down with it.
      }
    }
    for (const l of this.listeners) l();
  }

  get(): WorkflowProgress {
    return this.state;
  }

  /** Dismissal is PER INTENT, never a global flag -- a user who dismisses one workflow has said
   * nothing about a different one they switch to later (TRAP 8). */
  dismiss(intent: string) {
    this.state = { ...this.state, dismissedIntent: intent };
    this.persist();
  }

  /** The one carried subject (sub-plan C). Filled by an explicit act, cleared by the user.
   * Guarded like `visit()`: without the equality check, `workflow-rail.tsx`'s company-page
   * effect re-fires on every 30s universe refetch (a fresh array identity, not a real change)
   * and writes localStorage + notifies every subscriber for no state change. */
  setSubject(ticker: string | null) {
    if (this.state.subject === ticker) return;
    this.state = { ...this.state, subject: ticker };
    this.persist();
  }

  visit(label: string) {
    if (this.state.visited.includes(label)) return;
    this.state = { ...this.state, visited: [...this.state.visited, label] };
    this.persist();
  }

  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };
}

export const workflowProgressStore = new WorkflowProgressStore();

export function useWorkflowProgress(): WorkflowProgress {
  return useSyncExternalStore(
    workflowProgressStore.subscribe,
    () => workflowProgressStore.get(),
    // Server render: the empty state. The rail itself is already absent from a prerendered page
    // (it is gated on profile.workflow, which is unresolved react-query data at prerender time),
    // so this value never actually reaches a rendered rail server-side -- it exists so
    // useSyncExternalStore has a value to hydrate against if that gating ever changes (TRAP 2).
    () => EMPTY,
  );
}
