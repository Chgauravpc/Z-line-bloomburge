export function ZLLogo({ size = 32 }: { size?: number }) {
  return (
    <img
      src="/logo.png"
      alt="Z-Line"
      width={size}
      height={size}
      className="rounded-sm object-contain"
      style={{ width: size, height: size }}
    />
  );
}

export function ZLBrand({ size = 80 }: { size?: number }) {
  return <ZLLogo size={size} />;
}
