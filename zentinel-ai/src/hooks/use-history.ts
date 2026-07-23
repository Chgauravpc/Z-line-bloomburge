import { useQuery } from "@tanstack/react-query";
import { historyRepository } from "@/lib/repositories/history-repository";
import type { HistoryPeriod } from "@/lib/repositories/types";
import { mockHistory } from "@/lib/mock-fallback";
import { withFallback } from "./with-fallback";

export function useHistory(ticker: string, period: HistoryPeriod) {
  return useQuery({
    queryKey: ["history", ticker, period],
    queryFn: withFallback(
      () => historyRepository.get(ticker, period),
      () => mockHistory(ticker, period),
    ),
    staleTime: 60_000,
    enabled: Boolean(ticker),
  });
}
