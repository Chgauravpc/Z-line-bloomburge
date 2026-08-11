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
  /** Starting filters for the Overview/universe table. `sector` is only present when the
   * profile names exactly one industry. Named `universe` since the screener/universe merge --
   * this used to pre-fill the now-removed Screener tab specifically. */
  universe: { sector?: string };
  /**
   * The move a price must make before it is worth an alert. Personalisation only ever LOWERS
   * this, never raises it -- see server/profile.py. The server sends the number it actually
   * applied, so the UI cannot display one cut while the endpoint used another.
   */
  alertThresholdPct: number;
};

export type WorkflowStep = {
  /** A flat surface, resolved to a route by the CLIENT (lib/tabs.ts) -- never routed by the
   * server. Mutually exclusive with `route`. */
  surface: string | null;
  /** A parameterised route with one named `slot`, filled from the carried subject. */
  route: string | null;
  slot: string | null;
  /** "" for a surface step -- the client already owns that label; never invented here. */
  label: string;
  /** Why this step is in the sequence. The rail is a bookmark list without this. */
  why: string;
};

export type Workflow = {
  intent: string | null;
  label: string;
  steps: WorkflowStep[];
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
  /** Optional on purpose: a frontend deployed ahead of the backend must not crash on its
   * absence (docs/plans/SEQUENTIAL-WORKFLOWS-PLAN.md sections 10.3, 12). */
  workflow?: Workflow;
};

export const profileRepository = {
  get: () => apiGet<ProfileResponse>("/api/profile"),
};
