import { useEffect, useState } from "react";
import { Link } from "@tanstack/react-router";
import { useTheme } from "./theme-provider";
import { useDensity } from "./density-provider";
import {
  Moon,
  Sun,
  Terminal,
  Sparkles,
  LogOut,
  PanelRight,
  Keyboard,
  Minimize2,
  Maximize2,
} from "lucide-react";
import { aiConsoleState, useAiConsoleOpen } from "@/lib/ai-console-state";
import { mobileSidebarState } from "@/lib/mobile-sidebar-state";
import { shortcutsState } from "@/lib/shortcuts-state";
import { useBackendOnline } from "@/lib/backend-status";
import { sessionAuth, useSession } from "@/lib/session-auth";
import { useMarketState } from "@/hooks/use-market-state";

export function ShortcutsButton() {
  return (
    <button
      onClick={() => shortcutsState.toggle()}
      aria-label="Keyboard shortcuts"
      title="Keyboard shortcuts (?)"
      className="hidden h-8 w-8 items-center justify-center rounded-md text-muted-foreground transition hover:bg-surface hover:text-foreground sm:inline-flex"
    >
      <Keyboard className="h-4 w-4" />
    </button>
  );
}

export function MobileSidebarToggle() {
  return (
    <button
      onClick={() => mobileSidebarState.toggle()}
      aria-label="Toggle market panels"
      title="Market panels"
      className="inline-flex h-8 w-8 items-center justify-center rounded-md text-muted-foreground transition hover:bg-surface hover:text-foreground xl:hidden"
    >
      <PanelRight className="h-4 w-4" />
    </button>
  );
}

export function AiConsoleToggle() {
  const open = useAiConsoleOpen();

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "j") {
        e.preventDefault();
        aiConsoleState.toggle();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  return (
    <button
      onClick={() => aiConsoleState.toggle()}
      aria-label="Toggle AI console"
      title="AI Console (⌘J)"
      className={`inline-flex h-8 w-8 items-center justify-center rounded-md transition ${
        open
          ? "bg-primary/15 text-primary"
          : "text-muted-foreground hover:bg-surface hover:text-foreground"
      }`}
    >
      <Sparkles className="h-4 w-4" />
    </button>
  );
}

export function ThemeToggle() {
  const { theme, toggle } = useTheme();
  return (
    <button
      onClick={toggle}
      aria-label="Toggle theme"
      className="inline-flex h-8 w-8 items-center justify-center rounded-md text-muted-foreground transition hover:bg-surface hover:text-foreground"
    >
      {theme === "dark" ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
    </button>
  );
}

/**
 * I11. Spacing only -- the icon and label communicate a LAYOUT change, never a claim about
 * font size, which this feature deliberately never touches.
 */
export function DensityToggle() {
  const { density, toggle } = useDensity();
  return (
    <button
      onClick={toggle}
      aria-label={
        density === "compact" ? "Switch to comfortable spacing" : "Switch to compact spacing"
      }
      title={density === "compact" ? "Comfortable spacing" : "Compact spacing"}
      className="inline-flex h-8 w-8 items-center justify-center rounded-md text-muted-foreground transition hover:bg-surface hover:text-foreground"
    >
      {density === "compact" ? (
        <Maximize2 className="h-4 w-4" />
      ) : (
        <Minimize2 className="h-4 w-4" />
      )}
    </button>
  );
}

/**
 * The badge links to /profile, which is the only permanent way in.
 *
 * Before this it was inert, and the single link to /profile anywhere in the UI lived in the
 * first-run panel -- which renders on `/` alone and whose dismissal is sticky per browser by
 * design. `firstRunStore.reset()` exists to bring that panel back and its own comment says it
 * is "used by the 'show me this again' affordance on the profile page", so the only route to
 * the panel was the page the panel was the only route to. One click and a user was locked out
 * of their own profile until they guessed the URL.
 *
 * Signed out the badge stays inert rather than linking: /api/profile answers 401 without a
 * session, so a link would promise a page it cannot open. In practice <LoginGate> means this
 * branch is not reachable from the terminal, but a control that lies when it is reached is
 * worth the two lines to avoid.
 */
export function ProfileBadge() {
  const { username } = useSession();
  const name = username ?? "guest";
  const initials = name.slice(0, 2).toUpperCase();

  const identity = (
    <>
      <span className="inline-flex h-6 w-6 items-center justify-center rounded-full bg-primary/10 text-[10px] font-semibold text-primary">
        {initials}
      </span>
      <span className="hidden text-xs font-medium sm:inline">{name}</span>
    </>
  );

  return (
    <div className="flex items-center">
      {username ? (
        <Link
          to="/profile"
          aria-label={`Profile and preferences for ${name}`}
          title="Profile and preferences"
          className="inline-flex h-8 items-center gap-2 rounded-md pl-1 pr-2 text-muted-foreground transition hover:bg-surface hover:text-foreground"
          activeProps={{ className: "bg-surface text-foreground" }}
        >
          {identity}
        </Link>
      ) : (
        <span className="inline-flex h-8 items-center gap-2 rounded-md pl-1 pr-2 text-muted-foreground">
          {identity}
        </span>
      )}
      <button
        onClick={() => sessionAuth.logout()}
        aria-label="Log out"
        title="Log out"
        className="inline-flex h-8 w-8 items-center justify-center rounded-md text-muted-foreground transition hover:bg-surface hover:text-foreground"
      >
        <LogOut className="h-4 w-4" />
      </button>
    </div>
  );
}

export function StatusPill() {
  const online = useBackendOnline();
  const now = useClock();
  const time = now.toLocaleTimeString("en-US", { hour12: false, timeZone: "America/New_York" });

  return (
    <div
      className={`hidden items-center gap-1.5 rounded-md border px-2 py-1 text-[10px] font-medium tracking-wider md:inline-flex ${
        online
          ? "border-hairline bg-surface/50 text-muted-foreground"
          : "border-down/40 bg-down/10 text-down"
      }`}
    >
      <span
        className={`h-1.5 w-1.5 rounded-full ${online ? "bg-up" : "bg-down"} ${online ? "animate-pulse" : ""}`}
      />
      <Terminal className="h-3 w-3 text-primary" />
      <span className="uppercase">{online ? "API" : "Offline"}</span>
      <span className="mono tabular text-foreground/70">NYSE · {time} ET</span>
    </div>
  );
}

const _MARKET_STATE_LABEL: Record<string, string> = {
  open: "OPEN",
  "pre-market": "PRE-MARKET",
  "after-hours": "AFTER-HOURS",
  closed: "CLOSED",
};

/**
 * I4/D4. States the actual trading session -- read from NYSE's real published schedule
 * (holidays and early closes included), never inferred from tick silence. Deliberately a
 * separate chip from StatusPill: that one measures API reachability (I3), this one measures
 * whether the market is open, and cramming a second claim into one label is the bug D4/I4
 * exist to undo.
 *
 * "closed" is not a failure state -- it is the market's ordinary condition most hours of most
 * days -- so it is never rendered in the red/down tokens reserved for direction or failure.
 * On loading or error the chip renders nothing rather than guessing a state.
 */
export function MarketStateChip() {
  const { data, isLoading, isError } = useMarketState();
  if (isLoading || isError || !data) return null;

  const label = _MARKET_STATE_LABEL[data.state] ?? data.state.toUpperCase();
  const isOpen = data.state === "open";

  return (
    <div
      className={`hidden items-center gap-1.5 rounded-md border px-2 py-1 text-[10px] font-medium tracking-wider md:inline-flex ${
        isOpen
          ? "border-up/40 bg-up/10 text-up"
          : "border-hairline bg-surface/50 text-muted-foreground"
      }`}
    >
      <span
        className={`h-1.5 w-1.5 rounded-full ${isOpen ? "bg-up animate-pulse" : "bg-muted-foreground/50"}`}
      />
      <span className="uppercase">{label}</span>
    </div>
  );
}

function useClock(): Date {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const id = setInterval(() => setNow(new Date()), 1000);
    return () => clearInterval(id);
  }, []);
  return now;
}
