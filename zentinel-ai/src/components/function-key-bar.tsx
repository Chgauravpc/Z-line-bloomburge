import { useEffect } from "react";
import { useNavigate } from "@tanstack/react-router";
import { aiConsoleState } from "@/lib/ai-console-state";

const KEYS: { key: string; to?: string; action?: () => void }[] = [
  { key: "F1", to: "/" },
  { key: "F2", to: "/feed" },
  { key: "F3", to: "/portfolio" },
  { key: "F4", to: "/heatmap" },
  { key: "F5", to: "/messages" },
  { key: "F6", to: "/econ" },
  { key: "F7", to: "/earnings" },
  { key: "F8", to: "/world" },
  { key: "F9", to: "/news" },
  { key: "F10", to: "/screener" },
  { key: "F11", to: "/model" },
  { key: "F12", action: () => aiConsoleState.toggle() },
  { key: "F13", to: "/analysis" },
];

export function FunctionKeyBar() {
  const navigate = useNavigate();

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const k = KEYS.find((k) => k.key === e.key);
      if (!k) return;
      e.preventDefault();
      if (k.to) navigate({ to: k.to });
      else k.action?.();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [navigate]);

  return null;
}
