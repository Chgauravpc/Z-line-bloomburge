import { useQuery } from "@tanstack/react-query";
import { profileRepository } from "@/lib/repositories/profile-repository";
import { retryPolicy } from "./tracked-query";

/**
 * The caller's profile and the layout derived from it.
 *
 * Deliberately NOT wrapped in `tracked()`, unlike the read hooks. `/api/profile` answers 401 for
 * anyone not logged in, and that is an ordinary state here rather than an outage -- personalisation
 * requires an account, everything else works without one. Flipping the status pill to OFFLINE
 * because an anonymous visitor has no profile would be the pill lying about the backend.
 *
 * `retry: false` for the same reason: a 401 will not succeed on a second attempt, and every
 * anonymous page load would otherwise spend three requests discovering that.
 */
export function useProfile() {
  return useQuery({
    queryKey: ["profile"],
    queryFn: () => profileRepository.get(),
    staleTime: 5 * 60_000,
    retry: false,
  });
}
