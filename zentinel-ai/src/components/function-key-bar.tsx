import { useEffect } from "react";
import { useNavigate } from "@tanstack/react-router";
import { FUNCTION_KEYS } from "@/lib/shortcuts";

export function FunctionKeyBar() {
  const navigate = useNavigate();

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const k = FUNCTION_KEYS.find((k) => k.key === e.key);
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
