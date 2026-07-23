import { useQuery } from "@tanstack/react-query";
import { historyRepository } from "@/lib/repositories/history-repository";
import type { HistoryPeriod } from "@/lib/repositories/types";
import { tracked, retryPolicy } from "./tracked-query";

export function useHistory(ticker: string, period: HistoryPeriod) {
  return useQuery({
    queryKey: ["history", ticker, period],
    queryFn: tracked(() => historyRepository.get(ticker, period)),
    staleTime: 60_000,
    enabled: Boolean(ticker),
    retry: retryPolicy,
  });
}
