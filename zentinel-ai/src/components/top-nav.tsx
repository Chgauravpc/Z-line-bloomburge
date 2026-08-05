import { Link } from "@tanstack/react-router";
import { ZLBrand } from "./brand";
import { CommandBar } from "./command-bar";
import { TerminalTabs } from "./terminal-tabs";
import { TickerTape } from "./ticker-tape";
import {
  ThemeToggle,
  ProfileBadge,
  StatusPill,
  AiConsoleToggle,
  MobileSidebarToggle,
  ShortcutsButton,
} from "./top-nav-controls";

export function TopNav() {
  return (
    <header className="hairline-b sticky top-0 z-40 bg-background/90 backdrop-blur">
      <div className="mx-auto flex h-14 max-w-[1600px] items-center gap-2 px-3 sm:gap-4 sm:px-4 lg:px-6">
        <Link to="/" className="shrink-0">
          <ZLBrand />
        </Link>

        <div className="flex min-w-0 flex-1 justify-center">
          <CommandBar />
        </div>

        <div className="flex shrink-0 items-center gap-1">
          <StatusPill />
          <ShortcutsButton />
          <AiConsoleToggle />
          <MobileSidebarToggle />
          <ThemeToggle />
          <ProfileBadge />
        </div>
      </div>

      <TerminalTabs />
      <TickerTape />
    </header>
  );
}
