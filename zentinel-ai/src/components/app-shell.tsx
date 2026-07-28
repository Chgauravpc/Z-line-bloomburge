import type { ReactNode } from "react";
import { TopNav } from "./top-nav";
import { AiConsole } from "./ai-console";
import { TerminalSidebar } from "./terminal-sidebar";
import { FunctionKeyBar } from "./function-key-bar";
import { ContentErrorBoundary } from "./content-error-boundary";

export function AppShell({ children, aiContext }: { children: ReactNode; aiContext?: string }) {
  return (
    <div className="flex min-h-screen flex-col bg-background text-foreground">
      <TopNav />
      <div className="flex flex-1 overflow-hidden">
        <main className="flex-1 overflow-y-auto">
          <div className="mx-auto max-w-[1600px] px-4 py-5 lg:px-6">
            <ContentErrorBoundary>{children}</ContentErrorBoundary>
          </div>
        </main>
        <TerminalSidebar />
      </div>
      <FunctionKeyBar />
      <AiConsole context={aiContext} />
    </div>
  );
}
