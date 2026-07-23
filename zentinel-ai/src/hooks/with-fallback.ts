import { backendStatus } from "@/lib/backend-status";

export function withFallback<T>(real: () => Promise<T>, fallback: () => T): () => Promise<T> {
  return async () => {
    try {
      const data = await real();
      backendStatus.setOnline();
      return data;
    } catch {
      backendStatus.setOffline();
      return fallback();
    }
  };
}
