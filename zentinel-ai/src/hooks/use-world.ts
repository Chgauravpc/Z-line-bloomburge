import { useQuery } from "@tanstack/react-query";
import { worldRepository } from "@/lib/repositories/world-repository";
import { tracked, retryPolicy } from "./tracked-query";

export function useWorld() {
  return useQuery({
    queryKey: ["world"],
    queryFn: tracked(worldRepository.get),
    staleTime: 30_000,
    refetchInterval: 60_000,
    retry: retryPolicy,
  });
}
