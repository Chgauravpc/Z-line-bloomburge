/**
 * The tab strip's own definitions -- lifted out of `terminal-tabs.tsx` so the workflow rail
 * (server/profile.py's `_INTENT_STEPS`, resolved client-side per TRAP 1 in
 * docs/plans/SEQUENTIAL-WORKFLOWS-PLAN.md) can resolve a `surface` key to a route without a
 * second copy of the tab set. This is a pure lift: same array, same shape, no behaviour change.
 *
 * `surface` matches server/profile.py's CANONICAL_SURFACES, which is how the server's running
 * order is applied here without the client deciding what any role means. AI AGENTS is the one
 * exception: a frontend-only navigation hub (routes/ai-agents.tsx) with no server-side surface
 * of its own, so its `surface` value never matches anything in CANONICAL_SURFACES or a profile's
 * `layout.order` -- it always renders (this file's own array decides that, not the server), it
 * just never gets promoted or demoted by personalisation, the same as any surface no role or
 * intent table happens to mention.
 *
 * `n` travels WITH the tab and is never recomputed from position. A reader who knows MODEL is 12
 * must still find 12 beside MODEL after the strip is rearranged, or personalisation has taken
 * something away while claiming to help. (These numbers are the tab strip's own; the F-keys are a
 * separate mapping in function-key-bar.tsx, keyed by route, and are untouched by any of this.)
 */
export type Tab = { n: number; label: string; to: string; surface: string };

export const TABS: Tab[] = [
  { n: 1, label: "OVERVIEW", to: "/", surface: "universe" },
  // n=3 (LIVE FEED) was removed -- its only distinguishing content was a synthetic bid/ask
  // spread (server/routers/feed.py, deleted); Overview already reaches the same ticker via a
  // row click. A gap, not a renumbering, same as every other removal in this file.
  { n: 4, label: "PORT&RISK", to: "/portfolio", surface: "portfolio" },
  { n: 5, label: "HEATMAP", to: "/heatmap", surface: "heatmap" },
  { n: 6, label: "MSG", to: "/messages", surface: "messages" },
  { n: 7, label: "ECON", to: "/econ", surface: "econ" },
  { n: 8, label: "EARN", to: "/earnings", surface: "earnings" },
  { n: 9, label: "WORLD", to: "/world", surface: "world" },
  { n: 10, label: "NEWS", to: "/news", surface: "news" },
  // Reoccupies the slot SCREENER left behind -- a frontend-only hub, not a new backend surface.
  { n: 11, label: "AI AGENTS", to: "/ai-agents", surface: "ai_agents" },
  // n=12 (MODEL) and n=13 (ANALYSER) were removed by request, now that AI AGENTS links to both
  // -- gaps, not a renumbering, same as every other removal in this file. F11/F13
  // (lib/shortcuts.ts) are a separate array and still jump straight there either way.
];

/**
 * MODEL and ANALYSER still have real pages (/model, /analysis) -- only their persistent tab is
 * gone. Three of the five sequential-workflow sequences (server/profile.py's `_INTENT_STEPS`)
 * link directly to one of these two surfaces, so `resolveSurfaceRoute` below still needs to
 * resolve them for the rail (workflow-rail.tsx) and the AI-context step match (app-shell.tsx) --
 * without this, those steps would say "not available in this build yet", which is wrong: that
 * message exists for the backend-ahead-of-frontend deploy-skew case, not a deliberate removal.
 */
const ROUTES_WITHOUT_A_TAB: Record<string, { label: string; to: string }> = {
  model: { label: "MODEL", to: "/model" },
  analysis: { label: "ANALYSER", to: "/analysis" },
};

/**
 * The one place a surface resolves to a route for consumers other than the tab strip itself
 * (workflow-rail.tsx, app-shell.tsx) -- checks the visible tabs first, then the routes above, so
 * neither consumer needs its own copy of this fallback (the same TRAP 1 argument against a
 * fourth copy of the route table, one level down).
 */
export function resolveSurfaceRoute(surface: string): { label: string; to: string } | undefined {
  const tab = TABS.find((t) => t.surface === surface);
  if (tab) return { label: tab.label, to: tab.to };
  return ROUTES_WITHOUT_A_TAB[surface];
}
