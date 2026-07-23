import { useQuery } from "@tanstack/react-query";
import { secRepository } from "@/lib/repositories/sec-repository";
import { tracked, retryPolicy } from "./tracked-query";

export function useSec(ticker: string) {
  return useQuery({
    queryKey: ["sec", ticker],
    queryFn: tracked(() => secRepository.get(ticker)),
    staleTime: 5 * 60_000,
    enabled: Boolean(ticker),
    retry: retryPolicy,
  });
}
