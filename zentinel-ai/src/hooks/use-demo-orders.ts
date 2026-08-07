import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  demoOrdersRepository,
  type DemoOrder,
  type DemoOrderCreate,
} from "@/lib/repositories/demo-orders-repository";

const DEMO_ORDERS_KEY = ["demo-orders"];

/**
 * D6: the demo order blotter, server-side. Replaces lib/orders.ts's localStorage-backed
 * store -- still a DEMO log, never routed anywhere, same as before.
 */
export function useDemoOrders() {
  const qc = useQueryClient();
  const query = useQuery({
    queryKey: DEMO_ORDERS_KEY,
    queryFn: demoOrdersRepository.list,
  });
  const items = query.data ?? [];

  const recordMutation = useMutation({
    mutationFn: (body: DemoOrderCreate) => demoOrdersRepository.record(body),
    onSuccess: (saved) => {
      qc.setQueryData<DemoOrder[]>(DEMO_ORDERS_KEY, (prev) =>
        [saved, ...(prev ?? [])].slice(0, 100),
      );
    },
  });
  const clearMutation = useMutation({
    mutationFn: () => demoOrdersRepository.clear(),
    onSuccess: () => qc.setQueryData<DemoOrder[]>(DEMO_ORDERS_KEY, []),
  });

  return {
    items,
    isLoading: query.isLoading,
    record: (body: DemoOrderCreate) => recordMutation.mutate(body),
    clear: () => clearMutation.mutate(),
  };
}
