import { useQuery } from "@tanstack/react-query";
import { universeRepository } from "@/lib/repositories/universe-repository";
import { tracked, retryPolicy } from "./tracked-query";

export function useUniverse() {
  const query = useQuery({
    queryKey: ["universe"],
    queryFn: tracked(universeRepository.list),
    staleTime: 20_000,
    refetchInterval: 30_000,
    retry: retryPolicy,
  });
  // I10: `data` stays the plain UniverseItem[] every existing caller already expects; `asOf`
  // is additive (from the X-As-Of header, via universeRepository.list -- see there for why).
  return { ...query, data: query.data?.items, asOf: query.data?.asOf ?? null };
}
