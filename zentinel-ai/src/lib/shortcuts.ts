import { aiConsoleState } from "./ai-console-state";

export type FunctionKey = { key: string; label: string; to?: string; action?: () => void };

/**
 * The F-key map, in `lib` so the handler and the printed reference read the same array.
 *
 * A shortcut sheet kept in a second place goes stale the first time a route moves, and a sheet
 * that lies about what a key does is worse than having none.
 *
 * Labels match the tab strip's, though the NUMBERS shown there are deliberately unrelated to
 * these keys -- see the note in components/terminal-tabs.tsx.
 */
export const FUNCTION_KEYS: FunctionKey[] = [
  { key: "F1", label: "Universe", to: "/" },
  // F2 (Live Feed) was removed along with the tab -- see lib/tabs.ts.
  { key: "F3", label: "Portfolio & Risk", to: "/portfolio" },
  { key: "F4", label: "Heatmap", to: "/heatmap" },
  { key: "F5", label: "Messages", to: "/messages" },
  { key: "F6", label: "Econ / Macro", to: "/econ" },
  { key: "F7", label: "Earnings", to: "/earnings" },
  { key: "F8", label: "World Markets", to: "/world" },
  { key: "F9", label: "News & Alerts", to: "/news" },
  // Reoccupies the slot Screener left behind.
  { key: "F10", label: "AI Agents", to: "/ai-agents" },
  { key: "F11", label: "Modeling", to: "/model" },
  { key: "F12", label: "Toggle AI Console", action: () => aiConsoleState.toggle() },
  { key: "F13", label: "Stock Analyser", to: "/analysis" },
];
