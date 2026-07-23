import { useQuery } from "@tanstack/react-query";
import { econRepository } from "@/lib/repositories/econ-repository";
import { mockEcon } from "@/lib/mock-fallback";
import { withFallback } from "./with-fallback";

export function useEcon() {
  return useQuery({
    queryKey: ["econ"],
    queryFn: withFallback(econRepository.get, mockEcon),
    staleTime: 60_000,
    refetchInterval: 120_000,
  });
}
