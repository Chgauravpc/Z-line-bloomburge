import { useQuery } from "@tanstack/react-query";
import { newsRepository } from "@/lib/repositories/news-repository";
import { mockAlerts, mockNews } from "@/lib/mock-fallback";
import { withFallback } from "./with-fallback";

export function useNews() {
  return useQuery({
    queryKey: ["news"],
    queryFn: withFallback(newsRepository.list, mockNews),
    staleTime: 30_000,
    refetchInterval: 60_000,
  });
}

export function useAlerts() {
  return useQuery({
    queryKey: ["alerts"],
    queryFn: withFallback(newsRepository.alerts, mockAlerts),
    staleTime: 20_000,
    refetchInterval: 30_000,
  });
}
