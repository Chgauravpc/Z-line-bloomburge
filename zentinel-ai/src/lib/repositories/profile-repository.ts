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

export type SurfaceDefaults = {
  /** Starting filters. `sector` is only present when the profile names exactly one industry. */
  screener: { sector?: string };
  /**
   * The move a price must make before it is worth an alert. Personalisation only ever LOWERS
   * this, never raises it -- see server/profile.py. The server sends the number it actually
   * applied, so the UI cannot display one cut while the endpoint used another.
   */
  alertThresholdPct: number;
};

export type ProfileResponse = {
  profile: { role: string | null; intent: string | null; industries: string[] };
  layout: SurfaceLayout;
  defaults: SurfaceDefaults;
  options: {
    roles: Record<string, string>;
    intents: Record<string, string>;
    industries: string[];
  };
};

export const profileRepository = {
  get: () => apiGet<ProfileResponse>("/api/profile"),
};
