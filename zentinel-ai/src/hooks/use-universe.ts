import { useQuery } from "@tanstack/react-query";
import { universeRepository } from "@/lib/repositories/universe-repository";
import { tracked, retryPolicy } from "./tracked-query";

export function useUniverse() {
  return useQuery({
    queryKey: ["universe"],
    queryFn: tracked(universeRepository.list),
    staleTime: 20_000,
    refetchInterval: 30_000,
    retry: retryPolicy,
  });
}
