import type { ReactNode } from "react";
import { TopNav } from "./top-nav";
import { AiConsole } from "./ai-console";
import { TerminalSidebar } from "./terminal-sidebar";
import { FunctionKeyBar } from "./function-key-bar";
import { KeyboardShortcuts } from "./keyboard-shortcuts";
import { ContentErrorBoundary } from "./content-error-boundary";

export function AppShell({ children, aiContext }: { children: ReactNode; aiContext?: string }) {
  return (
    <div className="flex min-h-screen flex-col bg-background text-foreground">
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:fixed focus:top-2 focus:left-2 focus:z-50 focus:rounded-md focus:bg-primary focus:px-3 focus:py-2 focus:text-primary-foreground"
      >
        Skip to content
      </a>
      <TopNav />
      <div className="flex flex-1 overflow-hidden">
        <main id="main-content" className="flex-1 overflow-y-auto">
          <div className="mx-auto max-w-[1600px] px-4 py-5 lg:px-6">
            <ContentErrorBoundary>{children}</ContentErrorBoundary>
          </div>
        </main>
        <TerminalSidebar />
      </div>
      <FunctionKeyBar />
      <KeyboardShortcuts />
      <AiConsole context={aiContext} />
    </div>
  );
}
