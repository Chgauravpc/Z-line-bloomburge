import { Loader2, TriangleAlert, Inbox } from "lucide-react";
import { ApiError } from "@/lib/repositories/api-client";

/**
 * The three states every data surface can be in besides "has data", made explicit.
 *
 * Before this the terminal had a silent fourth state -- fetch failed, mock data shown --
 * which these replace. A panel now says it is loading, says it failed (and offers a retry),
 * or says it is genuinely empty. None of those invents a number.
 */

export function PanelLoading({ label = "Loading…", rows = 0 }: { label?: string; rows?: number }) {
  if (rows > 0) {
    return (
      <div className="panel-p space-y-2" aria-busy="true" aria-label={label}>
        {Array.from({ length: rows }).map((_, i) => (
          <div key={i} className="h-6 animate-pulse rounded bg-surface" />
        ))}
      </div>
    );
  }
  return (
    <div
      className="state-p flex items-center justify-center gap-2 text-[12px] text-muted-foreground"
      aria-busy="true"
    >
      <Loader2 className="h-4 w-4 animate-spin" />
      {label}
    </div>
  );
}

/** Turns whatever React Query threw into a line a user can act on. */
function describe(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 401) return "Your session has expired. Log in again.";
    if (error.status === 404) return "Not found.";
    if (error.status >= 500) return "The server had a problem. This is usually temporary.";
    return error.message || `Request failed (${error.status}).`;
  }
  // A thrown TypeError from fetch means the request never reached the server.
  return "Can't reach the terminal backend. Check that it's running.";
}

export function PanelError({
  error,
  onRetry,
  compact = false,
}: {
  error: unknown;
  onRetry?: () => void;
  compact?: boolean;
}) {
  return (
    <div
      className={`flex flex-col items-center justify-center gap-2 text-center ${compact ? "state-p-tight" : "state-p"}`}
      role="alert"
    >
      <TriangleAlert className="h-5 w-5 text-down" />
      <p className="max-w-sm text-[12px] text-muted-foreground">{describe(error)}</p>
      {onRetry && (
        <button
          onClick={onRetry}
          className="mt-1 rounded-md border border-hairline bg-card px-3 py-1.5 text-[11.5px] font-medium text-foreground hover:bg-surface"
        >
          Retry
        </button>
      )}
    </div>
  );
}

export function PanelEmpty({
  message = "Nothing here yet.",
  hint,
  icon = true,
}: {
  message?: string;
  hint?: React.ReactNode;
  icon?: boolean;
}) {
  return (
    <div className="state-p flex flex-col items-center justify-center gap-2 text-center">
      {icon && <Inbox className="h-5 w-5 text-muted-foreground" />}
      <p className="text-[12.5px] text-foreground">{message}</p>
      {hint && <p className="max-w-sm text-[11px] text-muted-foreground">{hint}</p>}
    </div>
  );
}
