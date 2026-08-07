import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { positionsRepository, type Position } from "@/lib/repositories/positions-repository";

const POSITIONS_KEY = ["positions"];

/**
 * D6: the user's own position notes, server-side. Replaces lib/positions.ts's
 * localStorage-backed store. `add`/`remove` keep the same argument shape
 * (`add(symbol, shares, avgCost)`, `remove(id)`) portfolio.tsx already calls -- only where
 * they come from changes.
 *
 * Unlike the watchlist, this waits for the server's response (`onSuccess`, not
 * `onMutate`) before updating the cache: the averaging math now happens server-side
 * (server/routers/positions.py), so the client showing a guessed average ahead of the real
 * one risks a visible correction a beat later. A position edit is rare enough that the
 * extra round trip is not the same UX cost a watchlist star would be.
 */
export function usePositions() {
  const qc = useQueryClient();
  const query = useQuery({
    queryKey: POSITIONS_KEY,
    queryFn: positionsRepository.list,
    staleTime: 30_000,
  });
  const items = query.data ?? [];

  const addMutation = useMutation({
    mutationFn: positionsRepository.add,
    onSuccess: (saved) => {
      qc.setQueryData<Position[]>(POSITIONS_KEY, (prev) => {
        const rest = (prev ?? []).filter((p) => p.symbol !== saved.symbol);
        return [...rest, saved].sort((a, b) => a.symbol.localeCompare(b.symbol));
      });
    },
  });
  const removeMutation = useMutation({
    mutationFn: (id: number) => positionsRepository.remove(id),
    onSuccess: (_data, id) => {
      qc.setQueryData<Position[]>(POSITIONS_KEY, (prev) => (prev ?? []).filter((p) => p.id !== id));
    },
  });

  return {
    items,
    isLoading: query.isLoading,
    add: (symbol: string, shares: number, avgCost: number) =>
      addMutation.mutate({ symbol: symbol.trim().toUpperCase(), shares, avgCost }),
    remove: (id: number) => removeMutation.mutate(id),
  };
}
