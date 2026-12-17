import { api, type Status } from "../api";

const NAV = [
  { key: "today", label: "Today", href: "#/today" },
  { key: "search", label: "Search", href: "#/search" },
  { key: "chat", label: "Chat", href: "#/chat" },
  { key: "topics", label: "Topics", href: "#/topics" },
  { key: "todos", label: "To-dos", href: "#/todos" },
  { key: "mood", label: "Mood", href: "#/mood" },
  { key: "rollups", label: "Rollups", href: "#/rollups" },
];

export function Sidebar({
  active,
  status,
  todoCount,
  onChange,
}: {
  active: string;
  status: Status | null;
  todoCount?: number;
  onChange?: () => void;
}) {
  const t = status?.transcriber;
  let engineLine = "Transcription model not loaded yet";
  let dot = "#A9B4B7";
  if (t?.loading) {
    engineLine = "Loading the transcription model…";
    dot = "#2443C8";
  } else if (t?.loaded) {
    engineLine = `${engineName(t.engine)} is loaded on your ${t.device === "cuda" || t.device === "mps" ? "GPU" : "CPU"}`;
    dot = "#1E8A6E";
  } else if (t) {
    engineLine = `${engineName(t.engine)} loads when needed`;
  }

  return (
    <nav aria-label="Main" className="sticky top-0 flex min-h-screen w-full flex-col gap-6 px-4 py-6">
      <div className="flex items-center gap-2.5 px-3">
        <svg width="22" height="22" viewBox="0 0 22 22" aria-hidden="true">
          <rect x="1" y="8" width="3" height="6" rx="1.5" fill="#2443C8" />
          <rect x="6" y="3" width="3" height="16" rx="1.5" fill="#2443C8" />
          <rect x="11" y="6" width="3" height="10" rx="1.5" fill="#2443C8" />
          <rect x="16" y="9" width="3" height="4" rx="1.5" fill="#2443C8" />
        </svg>
        <span className="font-serif text-[21px] font-semibold tracking-[-0.01em]">Daybook</span>
      </div>
      {status?.recorder.recording && active !== "today" ? (
        // A recording started with the shortcut or the tray shows up wherever you are.
        <button
          type="button"
          onClick={async () => {
            await api.post("/api/recording/stop").catch(() => undefined);
            onChange?.();
          }}
          className="flex h-11 cursor-pointer items-center justify-center gap-2.5 rounded-full border-0 bg-danger text-[15px] font-semibold text-white hover:opacity-90"
        >
          <span className="h-2.5 w-2.5 animate-pulse rounded-full bg-white" aria-hidden="true" />
          Recording {elapsed(status.recorder.elapsed_s)} · Stop and save
        </button>
      ) : (
        <a
          href="#/today?record"
          className="flex h-11 items-center justify-center gap-2.5 rounded-full bg-accent text-[15px] font-semibold text-white no-underline hover:bg-accent-dark hover:text-white"
        >
          <span className="h-2.5 w-2.5 rounded-full bg-white" aria-hidden="true" />
          New recording
        </a>
      )}
      <div className="flex flex-col gap-0.5">
        {NAV.map((item) => {
          const isActive = item.key === active;
          return (
            <a
              key={item.key}
              href={item.href}
              aria-current={isActive ? "page" : undefined}
              className={`flex min-h-10 items-center justify-between rounded-lg px-3 text-[15px] text-ink no-underline hover:bg-sidebar-hover hover:text-ink ${
                isActive ? "bg-panel font-semibold hover:bg-panel" : "font-medium"
              }`}
            >
              <span>{item.label}</span>
              {item.key === "todos" && todoCount ? <span className="text-[13px] font-medium text-muted">{todoCount}</span> : null}
            </a>
          );
        })}
      </div>
      <div className="mt-auto flex flex-col gap-2.5 border-t border-[#CDD5D4] px-3 pt-4 text-[13px] leading-[1.45] text-[#46535A]">
        <div className="flex items-baseline gap-2">
          <span className="h-2 w-2 flex-none rounded-full" style={{ background: dot }} aria-hidden="true" />
          <span>{engineLine}</span>
        </div>
        {status?.ai === "local" && (
          <div>{status.local_ai?.loading ? "Loading the local model…" : "Your notes are written on this computer. Nothing is sent to Claude."}</div>
        )}
        <div>Audio is kept for {status?.audio_retention_days ?? 60} days. Notes are kept until you delete them.</div>
        <a
          href="#/settings"
          aria-current={active === "settings" ? "page" : undefined}
          className={`-ml-2 self-start rounded-md px-2 py-1.5 text-ink no-underline hover:bg-sidebar-hover hover:text-ink ${
            active === "settings" ? "bg-panel font-bold" : "font-semibold"
          }`}
        >
          Settings
        </a>
        <a
          href="#/trash"
          aria-current={active === "trash" ? "page" : undefined}
          className={`-mt-2 -ml-2 self-start rounded-md px-2 py-1.5 text-ink no-underline hover:bg-sidebar-hover hover:text-ink ${
            active === "trash" ? "bg-panel font-bold" : "font-semibold"
          }`}
        >
          Trash
        </a>
      </div>
    </nav>
  );
}

export function engineName(engine: string): string {
  return (
    { "cohere-transcribe-2": "Transcribe 2", "cohere-transcribe-2-nano": "Transcribe 2 Nano", fake: "Test transcriber" }[engine] ??
    engine
  );
}

function elapsed(seconds: number): string {
  const s = Math.floor(seconds);
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}
