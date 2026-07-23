import { useQuery } from "@tanstack/react-query";
import { worldRepository } from "@/lib/repositories/world-repository";
import { mockWorld } from "@/lib/mock-fallback";
import { withFallback } from "./with-fallback";

export function useWorld() {
  return useQuery({
    queryKey: ["world"],
    queryFn: withFallback(worldRepository.get, mockWorld),
    staleTime: 30_000,
    refetchInterval: 60_000,
  });
}
