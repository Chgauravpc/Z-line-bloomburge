import { useQuery } from "@tanstack/react-query";
import { newsRepository } from "@/lib/repositories/news-repository";
import { tracked, retryPolicy } from "./tracked-query";

export function useNews() {
  return useQuery({
    queryKey: ["news"],
    queryFn: tracked(newsRepository.list),
    staleTime: 30_000,
    refetchInterval: 60_000,
    retry: retryPolicy,
  });
}

export function useAlerts() {
  return useQuery({
    queryKey: ["alerts"],
    queryFn: tracked(newsRepository.alerts),
    staleTime: 20_000,
    refetchInterval: 30_000,
    retry: retryPolicy,
  });
}
