export function ZLLogo({ size = 28 }: { size?: number }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 40 40"
      fill="none"
      aria-label="Z-Line Capital Group"
    >
      {}
      <path
        d="M6 8 H30 L10 30 H32"
        stroke="currentColor"
        strokeWidth="3.2"
        strokeLinecap="square"
        strokeLinejoin="miter"
        fill="none"
      />
      {}
      <path
        d="M18 6 V26 H36"
        stroke="var(--color-primary)"
        strokeWidth="3.2"
        strokeLinecap="square"
        strokeLinejoin="miter"
        fill="none"
      />
    </svg>
  );
}

export function ZLBrand({ compact = false }: { compact?: boolean }) {
  return (
    <div className="flex items-center gap-2.5">
      <ZLLogo size={28} />
      {!compact && (
        <div className="hidden leading-none sm:block">
          <div className="flex items-baseline gap-1.5">
            <span className="text-[13px] font-semibold tracking-[0.14em] text-foreground">
              Z-LINE
            </span>
            <span className="h-[1px] w-4 bg-primary" />
          </div>
          <div className="mt-1 text-[9px] font-medium tracking-[0.22em] text-muted-foreground">
            CAPITAL GROUP
          </div>
        </div>
      )}
    </div>
  );
}
