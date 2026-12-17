import type { ReactNode } from "react";
import { Panel } from "./ui";

export const select =
  "h-10 w-full max-w-[460px] rounded-xl border border-line bg-panel px-3 text-[15px] text-ink focus:border-accent";
export const input = "h-10 rounded-xl border border-line bg-panel px-3 text-[15px] text-ink focus:border-accent";

export function Section({ title, description, children }: { title: string; description?: string; children: ReactNode }) {
  return (
    <Panel className="flex flex-col gap-5 px-8 py-7">
      <div>
        <h2 className="m-0 text-[19px] font-semibold">{title}</h2>
        {description && <p className="mt-1 mb-0 max-w-[68ch] text-[15px] text-muted">{description}</p>}
      </div>
      {children}
    </Panel>
  );
}

export function Row({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return (
    <div className="flex flex-wrap items-start gap-x-8 gap-y-2">
      <div className="w-[220px] flex-none pt-2">
        <div className="text-[15px] font-semibold">{label}</div>
        {hint && <div className="mt-0.5 text-[13px] leading-snug text-muted">{hint}</div>}
      </div>
      <div className="min-w-[280px] flex-1">{children}</div>
    </div>
  );
}
