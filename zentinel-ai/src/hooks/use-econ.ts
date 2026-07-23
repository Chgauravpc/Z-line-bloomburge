import { useQuery } from "@tanstack/react-query";
import { econRepository } from "@/lib/repositories/econ-repository";
import { tracked, retryPolicy } from "./tracked-query";

export function useEcon() {
  return useQuery({
    queryKey: ["econ"],
    queryFn: tracked(econRepository.get),
    staleTime: 60_000,
    refetchInterval: 120_000,
    retry: retryPolicy,
  });
}
