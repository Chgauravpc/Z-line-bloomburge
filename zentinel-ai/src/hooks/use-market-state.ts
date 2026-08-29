import { useQuery } from "@tanstack/react-query";
import { marketStateRepository } from "@/lib/repositories/market-state-repository";
import { tracked, retryPolicy } from "./tracked-query";

export function useMarketState() {
  return useQuery({
    queryKey: ["market-state"],
    queryFn: tracked(marketStateRepository.get),
    staleTime: 30_000,
    refetchInterval: 60_000,
    retry: retryPolicy,
  });
}
