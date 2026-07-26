import { useMutation, useQuery } from "@tanstack/react-query";
import { analysisRepository } from "@/lib/repositories/analysis-repository";
import type { AnalysisAskRequest } from "@/lib/repositories/types";
import { tracked, retryPolicy } from "./tracked-query";

/**
 * A report generation spends a metered OpenRouter request against the shared 50/day
 * budget (see docs/ARCHITECTURE.md §7), so this is cached far longer than a live-data
 * hook -- switching tabs and back must not re-spend it. `enabled` guards on a real
 * capital figure so no request fires before the user has actually filled the form in.
 */
export function useAnalysis(ticker: string, capital: number, horizonMonths: number) {
  return useQuery({
    queryKey: ["analysis", ticker, capital, horizonMonths],
    queryFn: tracked(() => analysisRepository.get({ ticker, capital, horizonMonths })),
    enabled: Boolean(ticker) && capital > 0,
    staleTime: 15 * 60_000,
    retry: retryPolicy,
  });
}

/**
 * Not wrapped in tracked() -- a failed Q&A turn is answered in-band by the server
 * (same reasoning as useCopilot/useModelChat), not a backend-offline signal.
 */
export function useAnalysisAsk() {
  return useMutation({
    mutationFn: (body: AnalysisAskRequest) => analysisRepository.ask(body),
  });
}
