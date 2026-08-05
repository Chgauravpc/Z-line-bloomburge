import { useEffect, useState } from "react";
import { useTheme } from "./theme-provider";
import { Moon, Sun, Terminal, Sparkles, LogOut, PanelRight, Keyboard } from "lucide-react";
import { aiConsoleState, useAiConsoleOpen } from "@/lib/ai-console-state";
import { mobileSidebarState } from "@/lib/mobile-sidebar-state";
import { shortcutsState } from "@/lib/shortcuts-state";
import { useBackendOnline } from "@/lib/backend-status";
import { sessionAuth, useSession } from "@/lib/session-auth";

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

export function ProfileBadge() {
  const { username } = useSession();
  const name = username ?? "guest";
  const initials = name.slice(0, 2).toUpperCase();

  return (
    <div className="flex items-center">
      <span className="inline-flex h-8 items-center gap-2 rounded-md pl-1 pr-2 text-muted-foreground">
        <span className="inline-flex h-6 w-6 items-center justify-center rounded-full bg-primary/10 text-[10px] font-semibold text-primary">
          {initials}
        </span>
        <span className="hidden text-xs font-medium sm:inline">{name}</span>
      </span>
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
      <span className="uppercase">{online ? "Live" : "Offline"}</span>
      <span className="mono tabular text-foreground/70">NYSE · {time} ET</span>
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
