import { useEffect, useRef, useState } from "react";
import { api, ApiError, type EntrySummary, type RecorderStatus, type Settings, type Status, type TodayData, type Todo } from "../api";
import { useDialogs } from "../components/Confirm";
import { ProcessingSteps } from "../components/ProcessingSteps";
import { TodoCheck } from "../components/Todo";
import { Button, Chip, MoodChip, Panel, Waveform } from "../components/ui";
import { clock, duration, longDate, relativeDay, timestamp } from "../format";
import { usePolled } from "../hooks";
import { moodColor } from "../mood";
import { go } from "../router";

const UNFINISHED = new Set(["queued", "transcribing", "correcting", "understanding"]);

export default function TodayPage({ status, autoRecord, onChange }: { status: Status | null; autoRecord: boolean; onChange: () => void }) {
  const [busy, setBusy] = useState(false);
  const { data, refresh } = usePolled(() => api.get<TodayData>("/api/today"), busy ? 2000 : 15000);
  useEffect(() => {
    setBusy(!!data?.entries.some((e) => UNFINISHED.has(e.status)));
  }, [data]);

  const entries = data?.entries ?? [];
  const processing = entries.filter((e) => UNFINISHED.has(e.status)).length;

  return (
    <>
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="m-0 font-serif text-[40px] leading-[1.15] font-medium tracking-[-0.015em]">
            {data ? longDate(data.date) : " "}
          </h1>
          <p className="mt-1.5 mb-0 text-[15px] text-muted">{daySubtitle(entries.length, processing)}</p>
        </div>
      </header>

      {status && !status.ai_ready && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-[14px] bg-warn-soft px-5 py-3.5 text-[15px] text-warn-ink">
          <span>
            {status.ai === "local"
              ? "The local model isn't downloaded yet, so entries can't be summarized and filed."
              : "Choose who summarizes and files your entries: Claude, with your own API key, or a free model that runs on this computer."}{" "}
            Recordings are still saved and transcribed in the meantime.
          </span>
          <a href="#/settings" className="font-semibold text-warn-ink">
            Open Settings
          </a>
        </div>
      )}

      <div className="flex flex-wrap gap-5">
        <RecordCard autoRecord={autoRecord} onSaved={() => { refresh(); onChange(); }} />
        <UploadZone onUploaded={() => { refresh(); onChange(); }} />
      </div>

      {(data?.followups ?? []).map((f) => (
        <div
          key={f.entry_id}
          className="flex flex-wrap items-center justify-between gap-x-6 gap-y-3 rounded-[18px] bg-accent-soft px-6 py-[18px] text-accent-dark"
        >
          <div className="min-w-0 flex-[1_1_420px]">
            <div className="text-[13px] font-semibold">
              {f.open_questions === 1 ? "A question" : `${f.open_questions} questions`} about “{f.title ?? "your entry"}”, {relativeDay(f.recorded_at)}
            </div>
            <p className="mt-1 mb-0 font-serif text-[17px] leading-snug text-ink">{f.first_question}</p>
          </div>
          <span className="flex gap-2">
            <Button variant="primary" onClick={() => go(`followup/${f.entry_id}`)}>
              Answer
            </Button>
            <Button
              onClick={async () => {
                await api.post(`/api/entries/${f.entry_id}/followups/finish`);
                refresh();
              }}
            >
              Not this time
            </Button>
          </span>
        </div>
      ))}

      {entries.length > 0 && <DayRibbon entries={entries} />}

      <div className="flex flex-wrap items-start gap-5">
        <EntriesPanel entries={entries} loaded={!!data} onRetry={refresh} />
        <div className="flex flex-[2_1_300px] flex-col gap-5">
          <TodosPanel todos={data?.open_todos ?? []} total={data?.open_todo_count ?? 0} onChange={refresh} />
          {data && data.topics.length > 0 && <TopicsTodayPanel topics={data.topics} />}
        </div>
      </div>
    </>
  );
}

function daySubtitle(count: number, processing: number): string {
  if (count === 0) return "Nothing recorded yet today.";
  const words = ["No", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten"];
  const n = count <= 10 ? words[count] : String(count);
  let s = `${n} ${count === 1 ? "entry" : "entries"} so far.`;
  if (processing === 1) s += count === 1 ? " It's still being processed." : " One is still being processed.";
  else if (processing > 1) s += ` ${processing <= 10 ? words[processing] : processing} are still being processed.`;
  return s;
}

// ---- recording ---------------------------------------------------------------

function RecordCard({ autoRecord, onSaved }: { autoRecord: boolean; onSaved: () => void }) {
  const { confirm, toast } = useDialogs();
  const [rec, setRec] = useState<RecorderStatus | null>(null);
  const [levels, setLevels] = useState<number[]>([]);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [settings, setSettings] = useState<Settings | null>(null);
  const autoStarted = useRef(false);

  useEffect(() => {
    api.get<RecorderStatus>("/api/recording").then(setRec).catch(() => {});
    api.get<Settings>("/api/settings").then(setSettings).catch(() => {});
  }, []);

  const recording = !!rec?.recording;

  // Notice a recording started with the shortcut or from the tray.
  useEffect(() => {
    if (recording || saving) return;
    const id = window.setInterval(() => {
      api
        .get<RecorderStatus>("/api/recording")
        .then((s) => s.recording && setRec(s))
        .catch(() => {});
    }, 1500);
    return () => window.clearInterval(id);
  }, [recording, saving]);

  const savingRef = useRef(false);
  savingRef.current = saving;

  useEffect(() => {
    if (!recording) return;
    const id = window.setInterval(async () => {
      try {
        const s = await api.get<RecorderStatus>("/api/recording");
        setRec(s);
        setLevels((l) => [...l.slice(-59), s.level]);
        // Stopped with the shortcut or from the tray: show the new entry.
        if (!s.recording && !savingRef.current) onSaved();
      } catch {
        /* keep the last state */
      }
    }, 120);
    return () => window.clearInterval(id);
  }, [recording]);

  const start = async () => {
    setError(null);
    setLevels([]);
    try {
      setRec(await api.post<RecorderStatus>("/api/recording/start"));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  useEffect(() => {
    if (autoRecord && !autoStarted.current) {
      autoStarted.current = true;
      history.replaceState(null, "", "#/today");
      api.get<RecorderStatus>("/api/recording").then((s) => {
        if (!s.recording) start();
      });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [autoRecord]);

  const stop = async () => {
    setSaving(true);
    try {
      await api.post("/api/recording/stop");
      setRec({ recording: false, elapsed_s: 0, level: 0, error: null });
      toast("Saved. Daybook is transcribing it now.");
      onSaved();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
      setRec(await api.get<RecorderStatus>("/api/recording"));
    } finally {
      setSaving(false);
    }
  };

  const discard = async () => {
    const ok = await confirm({
      title: "Discard this recording?",
      body: "The audio you've recorded so far won't be saved. This can't be undone.",
      confirmLabel: "Discard recording",
      danger: true,
    });
    if (!ok) return;
    setRec(await api.post<RecorderStatus>("/api/recording/discard"));
  };

  return (
    <Panel label="Record" className="flex flex-[2_1_440px] flex-wrap items-center gap-7 px-8 py-7">
      <button
        type="button"
        aria-label={recording ? "Stop and save recording" : "Start recording"}
        onClick={recording ? stop : start}
        disabled={saving}
        className={`flex h-24 w-24 flex-none cursor-pointer items-center justify-center rounded-full border-0 bg-accent shadow-[0_0_0_10px_#E4E9FA] hover:bg-accent-dark disabled:opacity-60 ${recording ? "recording-pulse" : ""}`}
      >
        {recording ? (
          <svg width="30" height="30" viewBox="0 0 24 24" aria-hidden="true">
            <rect x="5" y="5" width="14" height="14" rx="3" fill="#FFFFFF" />
          </svg>
        ) : (
          <svg width="36" height="36" viewBox="0 0 24 24" fill="none" stroke="#FFFFFF" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <rect x="9" y="3" width="6" height="11" rx="3" />
            <path d="M5 11a7 7 0 0 0 14 0" />
            <path d="M12 18v3" />
          </svg>
        )}
      </button>
      <div className="flex min-w-[260px] flex-1 flex-col gap-2">
        {recording ? (
          <>
            <div className="flex items-baseline gap-3">
              <h2 className="m-0 text-[22px] font-semibold">Recording</h2>
              <span className="text-[22px] font-semibold tabular-nums text-accent">{timestamp(rec?.elapsed_s)}</span>
            </div>
            <LevelMeter levels={levels} />
            <div className="mt-1 flex flex-wrap gap-x-4 gap-y-1.5 text-[13px] text-muted">
              <span>Click the button to stop and save.</span>
              <button type="button" onClick={discard} className="cursor-pointer border-0 bg-transparent p-0 font-semibold text-danger hover:underline">
                Discard
              </button>
            </div>
          </>
        ) : (
          <>
            <h2 className="m-0 text-[22px] font-semibold">{saving ? "Saving…" : "Start recording"}</h2>
            <p className="m-0 max-w-[46ch] text-[15px] leading-[1.55] text-body">
              Talk through your day. When you stop, Daybook transcribes it on your GPU and files it under your topics.
            </p>
            <div className="mt-1 flex flex-wrap gap-x-[18px] gap-y-1.5 text-[13px] text-muted">
              <span>
                Microphone: {settings?.microphone ?? "system default"} <a href="#/settings">Change</a>
              </span>
            </div>
          </>
        )}
        {(error || rec?.error) && <p className="m-0 text-sm text-danger">{error ?? rec?.error}</p>}
      </div>
    </Panel>
  );
}

function LevelMeter({ levels }: { levels: number[] }) {
  const padded = [...Array(Math.max(0, 60 - levels.length)).fill(0), ...levels];
  return (
    <div className="flex h-9 items-center gap-[2px]" aria-hidden="true">
      {padded.map((v, i) => (
        <span key={i} className="block w-[3px] rounded-[2px] bg-accent" style={{ height: `${Math.max(6, Math.min(1, v * 2.2) * 100)}%`, opacity: v ? 1 : 0.25 }} />
      ))}
    </div>
  );
}

// ---- upload ------------------------------------------------------------------

function UploadZone({ onUploaded }: { onUploaded: () => void }) {
  const { toast } = useDialogs();
  const [over, setOver] = useState(false);
  const [uploading, setUploading] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const input = useRef<HTMLInputElement>(null);

  const upload = async (files: FileList | File[]) => {
    setError(null);
    let ok = 0;
    for (const file of Array.from(files)) {
      setUploading(file.name);
      const form = new FormData();
      form.append("file", file);
      form.append("last_modified", String(file.lastModified));
      try {
        await api.post("/api/entries/upload", form);
        ok++;
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      }
    }
    setUploading(null);
    if (ok) {
      toast(ok === 1 ? "Voice memo added. Transcribing it now." : `${ok} voice memos added.`);
      onUploaded();
    }
  };

  return (
    <section
      aria-label="Upload a voice memo"
      onDragOver={(e) => {
        e.preventDefault();
        setOver(true);
      }}
      onDragLeave={() => setOver(false)}
      onDrop={(e) => {
        e.preventDefault();
        setOver(false);
        if (e.dataTransfer.files.length) upload(e.dataTransfer.files);
      }}
      className={`flex flex-[1_1_280px] flex-col items-center justify-center gap-2 rounded-[18px] border-[1.5px] border-dashed p-7 text-center transition-colors ${
        over ? "border-accent bg-accent-soft" : "border-faint"
      }`}
    >
      <svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="#2443C8" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <path d="M12 16V4" />
        <path d="M7 9l5-5 5 5" />
        <path d="M5 20h14" />
      </svg>
      <div className="text-[17px] font-semibold">{uploading ? `Adding ${uploading}…` : "Drop a voice memo here"}</div>
      <div className="text-sm text-muted">
        or{" "}
        <button type="button" className="cursor-pointer border-0 bg-transparent p-0 text-sm text-accent underline" onClick={() => input.current?.click()}>
          browse your files
        </button>
      </div>
      <div className="text-[13px] text-muted">iPhone .m4a, .mp3 or .wav</div>
      {error && <div className="text-[13px] text-danger">{error}</div>}
      <input
        ref={input}
        type="file"
        multiple
        accept=".m4a,.mp3,.wav,.aac,.mp4,.ogg,.opus,.flac,.webm,audio/*"
        className="hidden"
        onChange={(e) => {
          if (e.target.files?.length) upload(e.target.files);
          e.target.value = "";
        }}
      />
    </section>
  );
}

// ---- the day ribbon ------------------------------------------------------------

function DayRibbon({ entries }: { entries: EntrySummary[] }) {
  const hourOf = (iso: string) => {
    const d = new Date(iso);
    return d.getHours() + d.getMinutes() / 60;
  };
  const first = Math.min(...entries.map((e) => hourOf(e.recorded_at)));
  const startHour = Math.min(6, Math.floor(first));
  const span = 24 - startHour;
  const marks: [string, number][] = [];
  for (let h = startHour; h <= 24; h += 3) {
    const label = h === 24 ? "Midnight" : h === 12 ? "Noon" : new Date(2000, 0, 1, h).toLocaleTimeString([], { hour: "numeric" });
    marks.push([label, ((h - startHour) / span) * 100]);
  }

  let lastLeft = -100;
  const placed = entries.map((e) => {
    let left = ((hourOf(e.recorded_at) - startHour) / span) * 100;
    if (left - lastLeft < 9) left = lastLeft + 9; // keep labels from overlapping
    left = Math.min(left, 92);
    lastLeft = left;
    return { e, left };
  });

  return (
    <Panel className="px-7 pt-6 pb-5">
      <div className="flex flex-wrap items-baseline justify-between gap-3">
        <h2 className="m-0 text-[17px] font-semibold">Your day so far</h2>
        <div className="flex flex-wrap items-center gap-3.5 text-[13px] text-muted">
          <span>Bar color shows mood:</span>
          {[
            ["#24508F", "Low"],
            ["#A3ABAF", "Neutral"],
            ["#A84E0C", "High"],
          ].map(([c, l]) => (
            <span key={l} className="flex items-center gap-1.5">
              <span className="h-3 w-3 rounded-[3px]" style={{ background: c }} />
              {l}
            </span>
          ))}
        </div>
      </div>
      <div className="overflow-x-auto overflow-y-hidden">
        <div className="relative mt-[18px] h-[132px] min-w-[760px]">
          <div className="absolute inset-x-0 top-12 h-px bg-line" />
          {placed.map(({ e, left }) => {
            const bars = Math.round(Math.min(40, Math.max(6, 6 + (e.duration_s ?? 0) / 25)));
            const note =
              e.status === "done"
                ? e.mood_label ?? ""
                : e.status === "failed"
                  ? "Needs attention"
                  : e.status === "needs_api_key"
                    ? "Waiting for setup"
                    : "Processing";
            return (
              <a
                key={e.id}
                href={`#/entry/${e.id}`}
                aria-label={`${clock(e.recorded_at)} entry, ${duration(e.duration_s)}, ${note}`}
                className="absolute top-0 flex flex-col gap-1 text-ink no-underline hover:text-ink"
                style={{ left: `${left}%` }}
              >
                <div style={{ width: bars * 5 }} className="h-24">
                  <Waveform peaks={e.waveform} color={moodColor(e.status === "done" ? e.mood_valence : null)} height={96} bars={bars} />
                </div>
                <span className="text-[13px] font-semibold">{clock(e.recorded_at)}</span>
                <span className="max-w-[140px] truncate text-xs text-muted">{note}</span>
              </a>
            );
          })}
        </div>
        <div className="relative mt-1.5 h-6 min-w-[760px] border-t border-line-soft text-xs text-muted">
          {marks.map(([label, p], i) => (
            <span
              key={label}
              className="absolute top-1.5 whitespace-nowrap"
              style={{ left: `${p}%`, transform: `translateX(${i === 0 ? "0" : i === marks.length - 1 ? "-100%" : "-50%"})` }}
            >
              {label}
            </span>
          ))}
        </div>
      </div>
    </Panel>
  );
}

// ---- entries -------------------------------------------------------------------

function EntriesPanel({ entries, loaded, onRetry }: { entries: EntrySummary[]; loaded: boolean; onRetry: () => void }) {
  return (
    <Panel className="flex-[3_1_520px] overflow-hidden">
      <h2 className="m-0 px-6 pt-[22px] pb-3.5 text-[17px] font-semibold">Entries</h2>
      {loaded && entries.length === 0 && (
        <p className="m-0 border-t border-line-soft px-6 py-5 text-[15px] text-muted">
          Record something or drop in a voice memo, and it will show up here.
        </p>
      )}
      {entries.map((e) => (
        <EntryRow key={e.id} e={e} onRetry={onRetry} />
      ))}
    </Panel>
  );
}

function EntryRow({ e, onRetry }: { e: EntrySummary; onRetry: () => void }) {
  const done = e.status === "done";
  const left = (
    <div className="w-[78px] flex-none">
      <div className="text-[15px] font-semibold">{clock(e.recorded_at)}</div>
      <div className="text-[13px] text-muted">{duration(e.duration_s)}</div>
    </div>
  );
  if (done) {
    return (
      <a href={`#/entry/${e.id}`} className="flex gap-5 border-t border-line-soft px-6 py-[18px] text-ink no-underline hover:bg-hover hover:text-ink">
        {left}
        <div className="flex min-w-0 flex-1 flex-col gap-2">
          <h3 className="m-0 font-serif text-[19px] leading-[1.3] font-medium">{e.title}</h3>
          <p className="m-0 font-serif text-[15px] leading-[1.6] text-body">{e.summary}</p>
          <div className="flex flex-wrap gap-1.5">
            {e.topics.map((t) => (
              <Chip key={t.id}>{t.name}</Chip>
            ))}
            <MoodChip valence={e.mood_valence} label={e.mood_label} />
          </div>
        </div>
      </a>
    );
  }
  const name = e.source === "upload" ? `Voice memo${e.original_filename ? `: ${e.original_filename}` : ""}` : "Recording";
  return (
    <div className="flex gap-5 border-t border-line-soft px-6 pt-[18px] pb-[22px]">
      {left}
      <div className="flex min-w-0 flex-1 flex-col gap-2.5">
        <h3 className="m-0 font-serif text-[19px] leading-[1.3] font-medium text-[#46535A]">
          <a href={`#/entry/${e.id}`} className="text-inherit no-underline hover:underline">
            {name}
          </a>
        </h3>
        <ProcessingSteps status={e.status} failedStage={e.failed_stage} />
        <EntryProblem e={e} onRetry={onRetry} />
      </div>
    </div>
  );
}

export function EntryProblem({ e, onRetry }: { e: { id: string; status: string; error: string | null }; onRetry: () => void }) {
  if (e.status === "needs_api_key") {
    return (
      <div className="text-[13px] text-muted">
        {e.error ?? "Waiting for setup."} <a href="#/settings">Open Settings</a>
      </div>
    );
  }
  if (e.status === "failed") {
    return (
      <div className="flex flex-wrap items-center gap-3 text-[13px]">
        <span className="text-danger">{e.error ?? "Something went wrong."}</span>
        <button
          type="button"
          className="cursor-pointer border-0 bg-transparent p-0 font-semibold text-accent hover:underline"
          onClick={async () => {
            await api.post(`/api/entries/${e.id}/retry`);
            onRetry();
          }}
        >
          Retry
        </button>
      </div>
    );
  }
  return <div className="text-[13px] text-muted">You can keep using Daybook while this runs.</div>;
}

// ---- side panels -----------------------------------------------------------------

function TodosPanel({ todos, total, onChange }: { todos: Todo[]; total: number; onChange: () => void }) {
  return (
    <Panel className="px-6 py-[22px]">
      <div className="flex items-baseline justify-between">
        <h2 className="m-0 text-[17px] font-semibold">Open to-dos</h2>
        {total > 0 && (
          <a href="#/todos" className="text-sm font-semibold">
            All {total}
          </a>
        )}
      </div>
      {todos.length === 0 ? (
        <p className="mt-3.5 mb-0 text-sm text-muted">Nothing open. To-dos you mention in an entry show up here.</p>
      ) : (
        <div className="mt-4 flex flex-col gap-3.5">
          {todos.map((t) => (
            <TodoCheck key={t.id} todo={t} onChange={onChange} />
          ))}
        </div>
      )}
    </Panel>
  );
}

function TopicsTodayPanel({ topics }: { topics: TodayData["topics"] }) {
  const created = topics.filter((t) => t.is_new);
  return (
    <Panel className="px-6 py-[22px]">
      <h2 className="m-0 text-[17px] font-semibold">Topics you mentioned today</h2>
      <div className="mt-3.5 flex flex-wrap gap-2 text-sm">
        {topics.map((t, i) => (
          <a
            key={t.id}
            href="#/topics"
            className={`rounded-full px-3 py-1.5 no-underline ${i === 0 && t.mentions > 1 ? "bg-accent-soft font-semibold text-accent-dark" : "bg-ground text-ink hover:text-ink"}`}
          >
            {t.name}
          </a>
        ))}
      </div>
      {created.length > 0 && (
        <p className="mt-3.5 mb-0 text-[13px] leading-normal text-muted">
          {created.length === 1 ? "One new topic was" : `${created.length} new topics were`} created today: {created.map((t) => t.name).join(", ")}.
        </p>
      )}
    </Panel>
  );
}

export { TodoCheck } from "../components/Todo";
