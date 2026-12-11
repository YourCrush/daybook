import type { EntryStatus } from "../api";

const STEPS: { key: EntryStatus; label: string }[] = [
  { key: "transcribing", label: "Transcribing" },
  { key: "correcting", label: "Fixing names and terms" },
  { key: "understanding", label: "Summarizing and filing under topics" },
];

const ORDER: Record<string, number> = { queued: -1, transcribing: 0, correcting: 1, understanding: 2, done: 3 };

export function ProcessingSteps({ status, failedStage }: { status: EntryStatus; failedStage: string | null }) {
  const current = status === "failed" || status === "needs_api_key" ? ORDER[failedStage ?? "transcribing"] : ORDER[status];
  const stopped = status === "failed" || status === "needs_api_key";
  const waiting = status === "needs_api_key";
  return (
    <ol aria-label="Processing steps" className="m-0 flex list-none flex-wrap gap-x-[18px] gap-y-2 p-0 text-[13px]">
      {STEPS.map((step, i) => {
        if (i < current) {
          return (
            <li key={step.key} className="flex items-center gap-1.5 text-good-ink">
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#1E8A6E" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <path d="M5 12l4 4 10-10" />
              </svg>
              {step.label.replace("Transcribing", "Transcribed")}
            </li>
          );
        }
        if (i === current) {
          return (
            <li
              key={step.key}
              className={`flex items-center gap-1.5 font-semibold ${waiting ? "text-warn-ink" : stopped ? "text-danger" : "text-accent"}`}
            >
              <span
                className={`box-border h-2.5 w-2.5 rounded-full border-2 ${
                  waiting ? "border-[#E8913A]" : stopped ? "border-danger" : "border-accent border-t-transparent motion-safe:animate-spin"
                }`}
                aria-hidden="true"
              />
              {step.label}
              {waiting ? " (waiting)" : stopped ? " (stopped)" : ""}
            </li>
          );
        }
        return (
          <li key={step.key} className="flex items-center gap-1.5 text-muted">
            <span className="box-border h-2.5 w-2.5 rounded-full border-2 border-faint" aria-hidden="true" />
            {step.label}
          </li>
        );
      })}
    </ol>
  );
}
