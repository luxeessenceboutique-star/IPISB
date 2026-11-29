import { Logo } from "@/components/Logo";

interface WordmarkProps {
  size?: number;
  dark?: boolean;
  showText?: boolean;
}

export function Wordmark({ size = 36, dark = false, showText = true }: WordmarkProps) {
  const inkColor = dark ? "var(--pal-paper)" : "var(--pal-ink)";
  const subColor = dark ? "var(--pal-soft)" : "var(--pal-primary)";
  return (
    <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
      <Logo size={size} mono={dark} onDark={dark} />
      {showText && (
      <div style={{ display: "flex", flexDirection: "column", lineHeight: 1 }}>
        <span style={{
          fontFamily: '"Plus Jakarta Sans", system-ui, sans-serif',
          fontWeight: 800,
          fontSize: size * 0.52,
          color: inkColor,
          letterSpacing: "-.01em",
        }}>IPISB</span>
        <span style={{
          fontFamily: '"Plus Jakarta Sans", system-ui, sans-serif',
          fontSize: size * 0.24,
          fontWeight: 600,
          letterSpacing: ".24em",
          textTransform: "uppercase" as const,
          color: subColor,
          marginTop: 3,
        }}>Connect</span>
      </div>
      )}
    </div>
  );
}
