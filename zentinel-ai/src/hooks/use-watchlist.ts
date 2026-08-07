import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { watchlistRepository } from "@/lib/repositories/watchlist-repository";

const WATCHLIST_KEY = ["watchlist"];

/**
 * D6: the watchlist, server-side. Replaces lib/watchlist.ts's localStorage-backed
 * useSyncExternalStore hook -- same `toggle(symbol)` shape callers already use, so most
 * call sites only need to switch where they get `toggle` from, not how they call it.
 *
 * Optimistic updates (via `onMutate`, not `onSuccess`) because a watchlist star has to feel
 * instant -- waiting on a round trip for something this low-stakes would be a regression
 * from the old local version's zero-latency toggle.
 */
export function useWatchlist() {
  const qc = useQueryClient();
  const query = useQuery({
    queryKey: WATCHLIST_KEY,
    queryFn: watchlistRepository.list,
    staleTime: 30_000,
  });
  const symbols = query.data ?? [];

  const addMutation = useMutation({
    mutationFn: (symbol: string) => watchlistRepository.add(symbol),
    onMutate: (symbol) => {
      qc.setQueryData<string[]>(WATCHLIST_KEY, (prev) =>
        prev && prev.includes(symbol) ? prev : [...(prev ?? []), symbol].sort(),
      );
    },
  });
  const removeMutation = useMutation({
    mutationFn: (symbol: string) => watchlistRepository.remove(symbol),
    onMutate: (symbol) => {
      qc.setQueryData<string[]>(WATCHLIST_KEY, (prev) => (prev ?? []).filter((s) => s !== symbol));
    },
  });

  const has = (symbol: string) => symbols.includes(symbol.trim().toUpperCase());

  const toggle = (symbol: string) => {
    const sym = symbol.trim().toUpperCase();
    if (!sym) return;
    if (has(sym)) removeMutation.mutate(sym);
    else addMutation.mutate(sym);
  };

  return { symbols, isLoading: query.isLoading, has, toggle };
}
