type LovableErrorOptions = {
  mechanism?: "manual" | "onerror" | "unhandledrejection" | "react_error_boundary";
  handled?: boolean;
  severity?: "error" | "warning" | "info";
};

type LovableEvents = {
  captureException?: (
    error: unknown,
    context?: Record<string, unknown>,
    options?: LovableErrorOptions,
  ) => void;
};

declare global {
  interface Window {
    __lovableEvents?: LovableEvents;
  }
}

// O3/OBS3/OBS5. `window.__lovableEvents` is never assigned anywhere in this repo, so the
// captureException call below was always a silent no-op -- every production React
// root-level crash was reported to nothing. `/api/errors/frontend` (server/routers/errors.py)
// is a real sink: it logs the crash through the backend's structured JSON logger. Both are
// fired -- __lovableEvents stays in case a Lovable-hosted deployment of this app does assign
// it, and the backend POST is the sink that's actually wired up today.
function postToBackend(
  error: unknown,
  context: Record<string, unknown>,
  options: LovableErrorOptions,
) {
  const message = error instanceof Error ? error.message : String(error);
  const stack = error instanceof Error ? error.stack : undefined;
  const body = JSON.stringify({
    message: message.slice(0, 2000),
    stack: stack?.slice(0, 4000),
    route: typeof context.route === "string" ? context.route : window.location.pathname,
    mechanism: options.mechanism,
    severity: options.severity,
  });

  // navigator.sendBeacon survives the page unloading (a crash during navigation is exactly
  // when a normal fetch can get cancelled); fall back to fetch with keepalive where it isn't
  // available. Best-effort, deliberately: a failure to REPORT a crash must never itself throw
  // and mask the original error from the user.
  try {
    if (navigator.sendBeacon) {
      const blob = new Blob([body], { type: "application/json" });
      navigator.sendBeacon("/api/errors/frontend", blob);
      return;
    }
  } catch {
    // fall through to fetch
  }
  fetch("/api/errors/frontend", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body,
    keepalive: true,
  }).catch(() => {
    // Reporting the crash must never itself throw.
  });
}

export function reportLovableError(error: unknown, context: Record<string, unknown> = {}) {
  if (typeof window === "undefined") return;
  const options: LovableErrorOptions = {
    mechanism: "react_error_boundary",
    handled: false,
    severity: "error",
  };
  window.__lovableEvents?.captureException?.(
    error,
    {
      source: "react_error_boundary",
      route: window.location.pathname,
      ...context,
    },
    options,
  );
  postToBackend(error, context, options);
}
