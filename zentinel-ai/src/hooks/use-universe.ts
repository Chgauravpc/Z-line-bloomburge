import { useQuery } from "@tanstack/react-query";
import { universeRepository } from "@/lib/repositories/universe-repository";
import { mockUniverse } from "@/lib/mock-fallback";
import { withFallback } from "./with-fallback";

export function useUniverse() {
  return useQuery({
    queryKey: ["universe"],
    queryFn: withFallback(universeRepository.list, mockUniverse),
    staleTime: 20_000,
    refetchInterval: 30_000,
  });
}
