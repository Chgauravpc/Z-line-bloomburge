import { useQuery } from "@tanstack/react-query";
import { feedRepository } from "@/lib/repositories/feed-repository";
import { tracked, retryPolicy } from "./tracked-query";

export function useFeed() {
  return useQuery({
    queryKey: ["feed"],
    queryFn: tracked(feedRepository.list),
    staleTime: 20_000,
    refetchInterval: 30_000,
    retry: retryPolicy,
  });
}
