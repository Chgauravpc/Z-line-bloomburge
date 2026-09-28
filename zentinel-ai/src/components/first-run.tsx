import { Link } from "@tanstack/react-router";
import { X, Keyboard, SlidersHorizontal, Sparkles, Terminal } from "lucide-react";
import { firstRunStore, useFirstRunDismissed } from "@/lib/first-run";
import { shortcutsState } from "@/lib/shortcuts-state";

/**
 * Shown once per browser, above the first screen a new account lands on.
 *
 * Deliberately an in-page panel rather than a modal tour: it does not block the terminal, it
 * does not step through anything, and dismissing it is one click. Every claim here points at
 * something that already exists -- there is no "coming soon" copy, and nothing is asserted
 * about data the panel has not loaded.
 */
export function FirstRun() {
  const dismissed = useFirstRunDismissed();
  if (dismissed) return null;

  return (
    <section className="mb-5 rounded-lg border border-primary/30 bg-primary/[0.04] p-4">
      <div className="mb-3 flex items-start justify-between gap-3">
        <div>
          <div className="text-[10px] font-semibold tracking-[0.2em] text-primary uppercase">
            Welcome
          </div>
          <h2 className="mt-1 text-[15px] font-semibold tracking-tight">
            Three things worth knowing before you start
          </h2>
        </div>
        <button
          onClick={() => firstRunStore.dismiss()}
          aria-label="Dismiss the welcome panel"
          className="shrink-0 rounded-md p-1 text-muted-foreground transition hover:bg-surface hover:text-foreground"
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      <div className="grid gap-3 sm:grid-cols-3">
        <Item
          icon={<Terminal className="h-3.5 w-3.5" />}
          title="The grid fills in over several minutes"
          body="The first sweep covers 5,536 tickers — all NYSE and Nasdaq common stock. Panels show loading, error or empty states — never a placeholder number standing in for real data."
        />
        {/* Named the MODEL tab until that tab was retired. The pages are still there, but the
            first thing a new account reads must not point at a tab that is not on screen -- the
            AI AGENTS tab is now the door to both, so it is the one to name. */}
        <Item
          icon={<Sparkles className="h-3.5 w-3.5" />}
          title="Three different AI surfaces"
          body="The AI console (⌘/Ctrl-J) answers questions about what is on screen. The AI AGENTS tab opens the other two: a modeling agent that returns Excel workbooks of live formulas, and an analyst agent that scores one ticker."
        />
        <Item
          icon={<Keyboard className="h-3.5 w-3.5" />}
          title="Function keys jump straight to a tab"
          body="F1–F13 each open one tab directly — see all shortcuts below for the map. They are a separate assignment from the numbers on the tab strip, not the same mapping. ⌘/Ctrl-K focuses the command bar."
        />
      </div>

      <div className="mt-3 flex flex-wrap items-center gap-2">
        <button
          onClick={() => shortcutsState.set(true)}
          className="inline-flex items-center gap-1.5 rounded-md border border-hairline bg-background px-2.5 py-1.5 text-[11.5px] text-foreground transition hover:border-primary/40"
        >
          <Keyboard className="h-3 w-3 text-primary" /> See all shortcuts
        </button>
        <Link
          to="/profile"
          className="inline-flex items-center gap-1.5 rounded-md border border-hairline bg-background px-2.5 py-1.5 text-[11.5px] text-foreground transition hover:border-primary/40"
        >
          <SlidersHorizontal className="h-3 w-3 text-primary" /> Set your role and sectors
        </Link>
        <button
          onClick={() => firstRunStore.dismiss()}
          className="text-[11.5px] text-muted-foreground transition hover:text-foreground"
        >
          Dismiss
        </button>
      </div>

      <p className="mt-2 text-[10.5px] text-muted-foreground">
        Setting a profile reorders the tabs and the Overview's default filters toward your work. It
        never hides anything, and you can switch back to the default order in one click.
      </p>
    </section>
  );
}

function Item({ icon, title, body }: { icon: React.ReactNode; title: string; body: string }) {
  return (
    <div className="rounded-md border border-hairline bg-background/60 p-3">
      <div className="mb-1 flex items-center gap-1.5 text-[11.5px] font-semibold text-foreground">
        <span className="text-primary">{icon}</span>
        {title}
      </div>
      <p className="text-[10.5px] leading-relaxed text-muted-foreground">{body}</p>
    </div>
  );
}
