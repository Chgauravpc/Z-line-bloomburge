import { Link } from "@tanstack/react-router";
import { ZLBrand } from "./brand";
import { CommandBar } from "./command-bar";
import { TerminalTabs } from "./terminal-tabs";
import { WorkflowRail } from "./workflow-rail";
import { TickerTape } from "./ticker-tape";
import { NewsTicker } from "./news-ticker";
import {
  ThemeToggle,
  DensityToggle,
  ProfileBadge,
  StatusPill,
  MarketStateChip,
  AiConsoleToggle,
  MobileSidebarToggle,
  ShortcutsButton,
} from "./top-nav-controls";

export function TopNav() {
  return (
    <header className="hairline-b sticky top-0 z-40 bg-background/90 backdrop-blur">
      <div className="mx-auto flex h-14 max-w-[1600px] items-center gap-2 px-3 sm:gap-4 sm:px-4 lg:px-6">
        <Link to="/" className="shrink-0">
          <ZLBrand size={40} />
        </Link>

        <div className="flex min-w-0 flex-1 justify-center">
          <CommandBar />
        </div>

        <div className="flex shrink-0 items-center gap-1">
          <MarketStateChip />
          <StatusPill />
          <ShortcutsButton />
          <AiConsoleToggle />
          <MobileSidebarToggle />
          <DensityToggle />
          <ThemeToggle />
          <ProfileBadge />
        </div>
      </div>

      <TerminalTabs />
      <WorkflowRail />
      <TickerTape />
      <NewsTicker />
    </header>
  );
}
