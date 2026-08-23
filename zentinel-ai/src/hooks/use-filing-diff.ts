import { useQuery } from "@tanstack/react-query";
import { filingDiffRepository } from "@/lib/repositories/filing-diff-repository";
import { retryPolicy, tracked } from "./tracked-query";

/**
 * ON DEMAND, never on mount -- `enabled` is false and the panel calls `refetch()`.
 *
 * A cache miss on the server fetches two complete filings from EDGAR (220,000 to 1,400,000
 * characters each) and the route is rate-limited to 30 comparisons per user per hour. Firing
 * that automatically would spend a third of somebody's hourly allowance every time they opened
 * a company page they had no intention of comparing, and put the load on EDGAR to match.
 *
 * The long `staleTime` matches the server's six-hour store: two consecutive filings do not
 * change, so re-asking gains nothing and costs the same two fetches if the server has evicted.
 */
export function useFilingDiff(ticker: string, form: string) {
  return useQuery({
    queryKey: ["filing-diff", ticker, form],
    queryFn: tracked(() => filingDiffRepository.get(ticker, form)),
    enabled: false,
    staleTime: 6 * 60 * 60_000,
    retry: retryPolicy,
  });
}
