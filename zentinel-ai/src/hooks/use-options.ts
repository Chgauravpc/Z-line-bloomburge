import { useMutation, useQuery } from "@tanstack/react-query";
import { optionsRepository, type OptionRequest } from "@/lib/repositories/options-repository";
import { tracked, retryPolicy } from "./tracked-query";

/** Observable inputs for a ticker: live spot, the Treasury curve, realised-volatility windows.
 *
 *  A short staleTime on purpose. The spot is the point of pricing here rather than in a
 *  workbook, and a calculator quoting a ten-minute-old underlying would be the thing this
 *  feature exists to avoid. */
export function useOptionInputs(ticker: string) {
  return useQuery({
    queryKey: ["options:inputs", ticker],
    queryFn: tracked(() => optionsRepository.inputs(ticker)),
    staleTime: 30_000,
    enabled: Boolean(ticker),
    retry: retryPolicy,
  });
}

/** Pricing is a mutation, not a query: it is an explicit act with the user's chosen volatility,
 *  and it should not re-run itself in the background under inputs they did not pick. */
export function useOptionPrice() {
  return useMutation({
    mutationFn: (req: OptionRequest) => optionsRepository.price(req),
  });
}
