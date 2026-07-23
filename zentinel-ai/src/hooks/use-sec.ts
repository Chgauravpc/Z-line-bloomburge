import { useQuery } from "@tanstack/react-query";
import { secRepository } from "@/lib/repositories/sec-repository";
import { mockSec } from "@/lib/mock-fallback";
import { withFallback } from "./with-fallback";

export function useSec(ticker: string) {
  return useQuery({
    queryKey: ["sec", ticker],
    queryFn: withFallback(
      () => secRepository.get(ticker),
      () => mockSec(ticker),
    ),
    staleTime: 5 * 60_000,
    enabled: Boolean(ticker),
    retry: 1,
  });
}
