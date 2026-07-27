import { apiGet } from "./api-client";

export type SurfaceLayout = {
  /** The surfaces in the order to offer them. Always every surface, only reordered. */
  order: string[];
  /** The order everyone gets before any personalisation -- the way back. */
  default: string[];
  personalised: boolean;
  /** Why it was arranged this way, in the user's own terms. Empty when it was not. */
  because: string;
};

export type ProfileResponse = {
  profile: { role: string | null; intent: string | null; industries: string[] };
  layout: SurfaceLayout;
  options: {
    roles: Record<string, string>;
    intents: Record<string, string>;
    industries: string[];
  };
};

export const profileRepository = {
  get: () => apiGet<ProfileResponse>("/api/profile"),
};
