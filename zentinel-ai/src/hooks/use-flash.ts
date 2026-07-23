import { useEffect, useRef, useState } from "react";

export function useFlash(value: number | undefined): "" | "flash-up" | "flash-down" {
  const prevRef = useRef(value);
  const [flash, setFlash] = useState<"" | "flash-up" | "flash-down">("");

  useEffect(() => {
    const prev = prevRef.current;
    prevRef.current = value;
    if (value === undefined || prev === undefined || value === prev) return;
    setFlash(value > prev ? "flash-up" : "flash-down");
    const t = setTimeout(() => setFlash(""), 500);
    return () => clearTimeout(t);
  }, [value]);

  return flash;
}
