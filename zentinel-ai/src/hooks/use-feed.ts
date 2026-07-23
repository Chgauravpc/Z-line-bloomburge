import { useQuery } from "@tanstack/react-query";
import { feedRepository } from "@/lib/repositories/feed-repository";
import { mockFeed } from "@/lib/mock-fallback";
import { withFallback } from "./with-fallback";

export function useFeed() {
  return useQuery({
    queryKey: ["feed"],
    queryFn: withFallback(feedRepository.list, mockFeed),
    staleTime: 20_000,
    refetchInterval: 30_000,
  });
}
