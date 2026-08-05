import { useEffect } from "react";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { FUNCTION_KEYS } from "@/lib/shortcuts";
import { shortcutsState, useShortcutsOpen } from "@/lib/shortcuts-state";

const isMac = typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.platform);
const MOD = isMac ? "⌘" : "Ctrl";

/** Everything not driven by the F-key table, gathered from the components that bind them. */
const OTHER = [
  { keys: [`${MOD}K`], label: "Focus the command bar", where: "command-bar.tsx" },
  { keys: [`${MOD}J`], label: "Toggle the AI console", where: "top-nav-controls.tsx" },
  { keys: ["Esc"], label: "Close the AI console", where: "ai-console.tsx" },
  { keys: ["?"], label: "Open this reference", where: "keyboard-shortcuts.tsx" },
];

export function KeyboardShortcuts() {
  const open = useShortcutsOpen();

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "?") return;
      // Never steal the key from someone typing -- the AI console and command bar are both
      // free-text inputs where "?" is an ordinary character.
      const el = e.target as HTMLElement | null;
      const tag = el?.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || el?.isContentEditable) return;
      e.preventDefault();
      shortcutsState.toggle();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  return (
    <Dialog open={open} onOpenChange={(v) => shortcutsState.set(v)}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-lg">
        <DialogHeader>
          <DialogTitle className="text-[15px]">Keyboard shortcuts</DialogTitle>
        </DialogHeader>

        <Section title="Navigation">
          {FUNCTION_KEYS.map((k) => (
            <Row key={k.key} keys={[k.key]} label={k.label} />
          ))}
        </Section>

        <Section title="Actions">
          {OTHER.map((s) => (
            <Row key={s.label} keys={s.keys} label={s.label} />
          ))}
        </Section>

        <p className="mt-1 text-[10.5px] leading-relaxed text-muted-foreground">
          F5 and F12 are also claimed by most browsers for reload and developer tools. The terminal
          asks for them first and usually wins, but if your browser takes one, use the tab strip or{" "}
          {MOD}J instead.
        </p>
      </DialogContent>
    </Dialog>
  );
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="mb-3">
      <div className="mb-1.5 text-[10px] font-semibold tracking-wider text-primary uppercase">
        {title}
      </div>
      <div className="flex flex-col">{children}</div>
    </div>
  );
}

function Row({ keys, label }: { keys: string[]; label: string }) {
  return (
    <div className="flex items-center justify-between gap-3 border-b border-dashed border-hairline py-1 last:border-0">
      <span className="text-[12px] text-foreground">{label}</span>
      <span className="flex shrink-0 gap-1">
        {keys.map((k) => (
          <kbd
            key={k}
            className="mono rounded border border-hairline bg-surface px-1.5 py-0.5 text-[10.5px] text-muted-foreground"
          >
            {k}
          </kbd>
        ))}
      </span>
    </div>
  );
}
