import { useNavigate } from "@tanstack/react-router";
import { aiConsoleState } from "@/lib/ai-console-state";

const KEYS: { key: string; label: string; to?: string; action?: () => void }[] = [
  { key: "F1", label: "UNIVERSE", to: "/" },
  { key: "F2", label: "FEED", to: "/feed" },
  { key: "F3", label: "RISK", to: "/portfolio" },
  { key: "F4", label: "HEATMAP", to: "/heatmap" },
  { key: "F5", label: "MSG", to: "/messages" },
  { key: "F6", label: "ECON", to: "/econ" },
  { key: "F7", label: "EARN", to: "/earnings" },
  { key: "F8", label: "WORLD", to: "/world" },
  { key: "F9", label: "NEWS", to: "/news" },
  { key: "F10", label: "SCREENER", to: "/screener" },
  { key: "F11", label: "MODEL", to: "/model" },
  { key: "F12", label: "AI CONSOLE", action: () => aiConsoleState.toggle() },
  { key: "F13", label: "ANALYSER", to: "/analysis" },
];

export function FunctionKeyBar() {
  const navigate = useNavigate();

  return (
    <div className="hairline-t sticky bottom-0 z-30 flex items-stretch overflow-x-auto bg-surface/80 backdrop-blur">
      {KEYS.map((k) => (
        <button
          key={k.key}
          onClick={() => (k.to ? navigate({ to: k.to }) : k.action?.())}
          className="mono hairline-r flex shrink-0 items-center gap-1.5 px-3 py-1.5 text-[10.5px] font-medium tracking-wide text-muted-foreground transition hover:bg-surface hover:text-foreground"
        >
          <span className="text-primary">{k.key}</span>
          <span>{k.label}</span>
        </button>
      ))}
    </div>
  );
}
