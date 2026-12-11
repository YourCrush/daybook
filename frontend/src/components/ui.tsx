import type { ReactNode } from "react";
import { moodChipStyle, moodColor, signed } from "../mood";

export function Panel({ children, className = "", label }: { children: ReactNode; className?: string; label?: string }) {
  return (
    <section aria-label={label} className={`rounded-[18px] bg-panel ${className}`}>
      {children}
    </section>
  );
}

export function MoodChip({ valence, label, showValue = false }: { valence: number | null; label: string | null; showValue?: boolean }) {
  if (valence == null && !label) return null;
  const style = moodChipStyle(valence);
  return (
    <span className="inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-[13px]" style={style}>
      <span className="h-2 w-2 rounded-full" style={{ background: moodColor(valence) }} aria-hidden="true" />
      {label ?? "Mood"}
      {showValue && valence != null ? `, ${signed(valence)}` : ""}
    </span>
  );
}

export function Chip({ children, href }: { children: ReactNode; href?: string }) {
  const cls = "rounded-full bg-ground px-2.5 py-0.5 text-[13px] text-ink no-underline";
  return href ? (
    <a href={href} className={`${cls} hover:bg-line-soft`}>
      {children}
    </a>
  ) : (
    <span className={cls}>{children}</span>
  );
}

export function Button({
  children,
  onClick,
  variant = "secondary",
  disabled,
  type = "button",
  className = "",
}: {
  children: ReactNode;
  onClick?: () => void;
  variant?: "primary" | "secondary" | "dark" | "danger" | "ghost";
  disabled?: boolean;
  type?: "button" | "submit";
  className?: string;
}) {
  const styles = {
    primary: "bg-accent text-white hover:bg-accent-dark border-transparent",
    secondary: "bg-panel text-ink border-[#B9C3C5] hover:bg-hover",
    dark: "bg-ink text-white border-transparent hover:bg-[#2b3a42]",
    danger: "bg-danger text-white border-transparent hover:bg-[#8f1c13]",
    ghost: "bg-transparent text-accent border-transparent hover:bg-accent-soft",
  }[variant];
  return (
    <button
      type={type}
      onClick={onClick}
      disabled={disabled}
      className={`inline-flex h-10 items-center justify-center gap-2 rounded-full border px-4 text-sm font-semibold transition-colors disabled:cursor-not-allowed disabled:opacity-50 ${styles} ${className}`}
    >
      {children}
    </button>
  );
}

export function Waveform({
  peaks,
  color,
  height = 36,
  bars = 48,
  progress,
  onSeek,
}: {
  peaks: number[] | null;
  color: string;
  height?: number;
  bars?: number;
  progress?: number;
  onSeek?: (fraction: number) => void;
}) {
  const values = resample(peaks ?? [], bars);
  return (
    <div
      className={`flex h-full w-full items-center gap-[2px] ${onSeek ? "cursor-pointer" : ""}`}
      style={{ height }}
      onClick={(e) => {
        if (!onSeek) return;
        const rect = e.currentTarget.getBoundingClientRect();
        onSeek(Math.min(Math.max((e.clientX - rect.left) / rect.width, 0), 1));
      }}
      aria-hidden="true"
    >
      {values.map((v, i) => (
        <span
          key={i}
          className="block flex-1 rounded-[2px]"
          style={{
            minWidth: 2,
            height: `${Math.max(10, v * 100)}%`,
            background: color,
            opacity: progress != null && i / values.length > progress ? 0.35 : 1,
          }}
        />
      ))}
    </div>
  );
}

function resample(values: number[], n: number): number[] {
  if (!values.length) return Array.from({ length: n }, (_, i) => 0.3 + 0.2 * Math.abs(Math.sin(i)));
  return Array.from({ length: n }, (_, i) => {
    const a = Math.floor((i * values.length) / n);
    const b = Math.max(a + 1, Math.floor(((i + 1) * values.length) / n));
    const slice = values.slice(a, b);
    return slice.reduce((sum, v) => sum + v, 0) / slice.length;
  });
}

export function Spinner({ className = "" }: { className?: string }) {
  return (
    <span
      className={`inline-block h-2.5 w-2.5 rounded-full border-2 border-accent border-t-transparent motion-safe:animate-spin ${className}`}
      aria-hidden="true"
    />
  );
}
