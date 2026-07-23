import { ApiError } from "@/lib/repositories/api-client";
import { backendStatus } from "@/lib/backend-status";

/**
 * Wraps a repository call so the backend-status pill reflects reality, then re-throws.
 *
 * This replaces `withFallback`, which on any failure quietly substituted generated mock
 * data and flipped the header to "DEMO DATA". That hid outages behind plausible numbers --
 * the worst failure mode this codebase has -- and made "the data looks wrong" the only
 * symptom of "the backend is down". Now a failed fetch stays failed: React Query surfaces
 * the error, the component shows an error state with a retry, and the pill reads OFFLINE.
 *
 * The status ping is the one thing worth keeping from the old wrapper: success means the
 * API answered, failure means it did not.
 */
export function tracked<T>(fn: () => Promise<T>): () => Promise<T> {
  return async () => {
    try {
      const data = await fn();
      backendStatus.setOnline();
      return data;
    } catch (err) {
      backendStatus.setOffline();
      throw err;
    }
  };
}

/**
 * React Query retry policy shared by every data hook: retry transient failures a few times,
 * but never a 4xx -- a 400/401/404 will answer the same way next time, so retrying only
 * delays the error state the user needs to see.
 */
export function retryPolicy(failureCount: number, error: unknown): boolean {
  if (error instanceof ApiError && error.status >= 400 && error.status < 500) return false;
  return failureCount < 3;
}
