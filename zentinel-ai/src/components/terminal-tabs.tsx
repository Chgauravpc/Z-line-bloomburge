import { Link, useRouterState } from "@tanstack/react-router";
import { useMemo } from "react";
import { useProfile } from "@/hooks/use-profile";
import { tabOrderStore, usePrefersDefaultTabOrder } from "@/lib/tab-order";
import { TABS } from "@/lib/tabs";

export function TerminalTabs() {
  const pathname = useRouterState({ select: (s) => s.location.pathname });

  const { data: profile } = useProfile();
  const layout = profile?.layout;
  const prefersDefault = usePrefersDefaultTabOrder();

  // Reorder, never filter. `rest` is always every tab that is not pinned, sorted by where the
  // server put its surface -- a surface the server does not mention keeps its place at the back
  // rather than disappearing, which is the same "order, never hide" rule the server enforces.
  //
  // Tab 1 stays pinned as home. Tab 2 (the "whichever company is open, or today's top mover"
  // preview) was removed by request -- every OVERVIEW row is now a click straight to a company
  // page (universe-table.tsx), which made a second, always-visible slot for a semi-random ticker
  // read as clutter rather than a shortcut. Numbers on the remaining tabs are untouched (3-13),
  // matching the rule below that a tab's number travels WITH it and is never recomputed from
  // position -- there is now simply a gap at 2 rather than a renumbering.
  const ordered = useMemo(() => {
    const rest = TABS.filter((t) => t.n !== 1);
    if (!layout || prefersDefault || !layout.personalised) return rest;
    const rank = new Map(layout.order.map((surface, i) => [surface, i]));
    // A frontend-only tab (AI AGENTS' `ai_agents` surface, lib/tabs.ts) has no entry in the
    // server's `layout.order` at all -- a single shared "infinity" fallback would sort it after
    // every real-ranked surface regardless of where it sits by default, so it would visibly jump
    // to the very end the moment ANY personalisation applied, then jump back on "default order".
    // Instead it keeps its place relative to whichever ranked surface precedes it in TABS' own
    // sequence, so its position stays stable whether or not personalisation is active.
    const fallbackRank = (tab: (typeof rest)[number]) => {
      const idx = rest.indexOf(tab);
      for (let i = idx - 1; i >= 0; i--) {
        const r = rank.get(rest[i].surface);
        if (r != null) return r + 0.5;
      }
      return -1;
    };
    return [...rest].sort(
      (a, b) => (rank.get(a.surface) ?? fallbackRank(a)) - (rank.get(b.surface) ?? fallbackRank(b)),
    );
  }, [layout, prefersDefault]);

  return (
    <div className="hairline-b flex items-stretch overflow-x-auto bg-surface/60">
      <TabItem n={1} label="OVERVIEW" to="/" active={pathname === "/"} />
      {ordered.map((t) => (
        <TabItem
          key={t.to}
          n={t.n}
          label={t.label}
          to={t.to}
          active={pathname === t.to || pathname.startsWith(`${t.to}/`)}
        />
      ))}
      {layout?.personalised ? (
        <button
          type="button"
          onClick={() => tabOrderStore.set(!prefersDefault)}
          title={
            prefersDefault
              ? "Showing the default order. Click to arrange these tabs for your profile."
              : `Arranged for ${layout.because}. Click to show the default order.`
          }
          className="mono ml-auto shrink-0 px-3 py-1.5 text-[10px] tracking-wide text-muted-foreground/70 hover:text-foreground"
        >
          {prefersDefault ? "DEFAULT ORDER" : "ARRANGED FOR YOU"}
        </button>
      ) : null}
    </div>
  );
}

function TabItem({
  n,
  label,
  to,
  active,
}: {
  n: number;
  label: string;
  to: string;
  active: boolean;
}) {
  return (
    <Link
      to={to}
      className={`mono hairline-r flex shrink-0 items-center gap-1 px-3 py-1.5 text-[11px] font-semibold tracking-wide transition ${
        active
          ? "bg-primary text-primary-foreground"
          : "text-muted-foreground hover:bg-surface hover:text-foreground"
      }`}
    >
      <span className={active ? "text-primary-foreground/70" : "text-muted-foreground/60"}>
        {n}
      </span>
      <span>·</span>
      <span>{label}</span>
    </Link>
  );
}
