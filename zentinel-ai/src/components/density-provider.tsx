import { createContext, useContext, useEffect, useState, type ReactNode } from "react";

type Density = "comfortable" | "compact";
type Ctx = { density: Density; toggle: () => void; setDensity: (d: Density) => void };

const DensityCtx = createContext<Ctx | null>(null);

const STORAGE_KEY = "z-terminal-density";

/**
 * I11. Client-side only, same pattern as ThemeProvider (theme-provider.tsx) -- a personal
 * display preference, not an account setting, so it needs no sign-in and does not follow the
 * user across devices. "comfortable" needs no attribute at all: styles.css's tokens already
 * default to the comfortable values, so the ABSENCE of data-density is itself the default
 * state, exactly like light mode needing no .dark class.
 */
export function DensityProvider({ children }: { children: ReactNode }) {
  const [density, setDensityState] = useState<Density>("comfortable");

  useEffect(() => {
    try {
      const stored = window.localStorage.getItem(STORAGE_KEY) as Density | null;
      if (stored === "compact" || stored === "comfortable") setDensityState(stored);
    } catch {}
  }, []);

  useEffect(() => {
    const root = document.documentElement;
    if (density === "compact") root.setAttribute("data-density", "compact");
    else root.removeAttribute("data-density");
    try {
      window.localStorage.setItem(STORAGE_KEY, density);
    } catch {}
  }, [density]);

  const value: Ctx = {
    density,
    setDensity: setDensityState,
    toggle: () => setDensityState((d) => (d === "compact" ? "comfortable" : "compact")),
  };

  return <DensityCtx.Provider value={value}>{children}</DensityCtx.Provider>;
}

export function useDensity() {
  const ctx = useContext(DensityCtx);
  if (!ctx) throw new Error("useDensity must be used within DensityProvider");
  return ctx;
}
