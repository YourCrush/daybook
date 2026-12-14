import { useEffect, useState, type ReactNode } from "react";
import { api, ApiError, type BackupStatus, type DesktopStatus, type Microphone, type Settings, type Status, type VocabWord } from "../api";
import { useDialogs } from "../components/Confirm";
import { Button, Panel } from "../components/ui";
import { clock, longDate } from "../format";

const MODELS = [
  { id: "claude-opus-5-5", label: "Claude Opus 5.5 (best quality)" },
  { id: "claude-sonnet-5-5", label: "Claude Sonnet 5.5 (cheaper)" },
  { id: "claude-haiku-5-5", label: "Claude Haiku 5.5 (cheapest)" },
];

const LANGUAGES: [string, string][] = [
  ["", "Detect automatically"],
  ["en", "English"],
  ["es", "Spanish"],
  ["fr", "French"],
  ["de", "German"],
  ["it", "Italian"],
  ["pt", "Portuguese"],
  ["nl", "Dutch"],
  ["pl", "Polish"],
  ["el", "Greek"],
  ["ar", "Arabic"],
  ["ja", "Japanese"],
  ["ko", "Korean"],
  ["vi", "Vietnamese"],
  ["zh", "Chinese"],
];

export default function SettingsPage({ status, onChange }: { status: Status | null; onChange: () => void }) {
  const [settings, setSettings] = useState<Settings | null>(null);
  const [mics, setMics] = useState<Microphone[]>([]);
  const [desktop, setDesktop] = useState<DesktopStatus | null>(null);
  const { toast } = useDialogs();

  const loadDesktop = () => api.get<DesktopStatus>("/api/desktop").then(setDesktop);
  useEffect(() => {
    api.get<Settings>("/api/settings").then(setSettings);
    api.get<Microphone[]>("/api/microphones").then(setMics);
    loadDesktop();
  }, []);

  const update = async (patch: Partial<Settings> | Record<string, unknown>, message = "Saved.") => {
    const next = await api.patch<Settings>("/api/settings", patch);
    setSettings(next);
    toast(message);
    onChange();
  };

  if (!settings) return null;

  return (
    <>
      <header>
        <h1 className="m-0 font-serif text-[40px] leading-[1.15] font-medium tracking-[-0.015em]">Settings</h1>
      </header>

      <ApiKeySection status={status} onChange={onChange} />

      <Section title="Recording" description="Daybook records from this microphone when you press the record button.">
        <Row label="Microphone">
          <select
            className={select}
            value={settings.microphone ?? ""}
            onChange={(e) => update({ microphone: e.target.value || null })}
          >
            <option value="">System default</option>
            {mics.map((m) => (
              <option key={m.index} value={m.name}>
                {m.name}
                {m.default ? " (default)" : ""}
              </option>
            ))}
            {settings.microphone && !mics.some((m) => m.name === settings.microphone) && (
              <option value={settings.microphone}>{settings.microphone} (not connected)</option>
            )}
          </select>
        </Row>
        {desktop && desktop.platform !== "linux" && (
          <Row label="Shortcut" hint="Starts and stops a recording from any app, even with Daybook minimized.">
            <div className="flex flex-col gap-2">
              <select
                className={select}
                value={settings.hotkey}
                onChange={async (e) => {
                  await update({ hotkey: e.target.value as Settings["hotkey"] });
                  loadDesktop();
                }}
              >
                {(desktop.hotkey_choices ?? []).map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.label}
                  </option>
                ))}
                <option value="off">Off</option>
              </select>
              <HotkeyNote d={desktop} />
            </div>
          </Row>
        )}
        {desktop?.platform === "win32" && desktop.has_window && (
          <Row
            label="When you close the window"
            hint="The tray is the notification area by the clock. While Daybook is in the tray, the shortcut and scheduled backups and rollups keep working."
          >
            <select
              className={select}
              value={settings.close_to_tray ? "tray" : "quit"}
              onChange={(e) => update({ close_to_tray: e.target.value === "tray" })}
            >
              <option value="quit">Quit Daybook</option>
              <option value="tray">Keep running in the tray</option>
            </select>
          </Row>
        )}
      </Section>

      <Section title="Transcription" description="Speech is transcribed on your own GPU. Audio never leaves this computer.">
        <Row label="Model" hint="Nano is faster and lighter, and slightly less accurate.">
          <select className={select} value={settings.transcriber} onChange={(e) => update({ transcriber: e.target.value })}>
            <option value="cohere-transcribe-2">Cohere Transcribe 2 (about 4.5 GB of GPU memory)</option>
            <option value="cohere-transcribe-2-nano">Cohere Transcribe 2 Nano (smaller)</option>
          </select>
        </Row>
        <Row label="Language">
          <select className={select} value={settings.language ?? ""} onChange={(e) => update({ language: e.target.value || null })}>
            {LANGUAGES.map(([code, name]) => (
              <option key={code} value={code}>
                {name}
              </option>
            ))}
          </select>
        </Row>
        <Row label="Free GPU memory after" hint="The model unloads when idle, so games and other apps get the GPU back.">
          <select
            className={select}
            value={settings.unload_after_minutes}
            onChange={(e) => update({ unload_after_minutes: Number(e.target.value) })}
          >
            {[1, 5, 15, 30, 60].map((m) => (
              <option key={m} value={m}>
                {m} {m === 1 ? "minute" : "minutes"} idle
              </option>
            ))}
          </select>
        </Row>
      </Section>

      <Section title="Topics" description="How eagerly Daybook creates new topics instead of reusing the ones you have.">
        <Row label="New topics">
          <div className="flex w-full max-w-[460px] flex-col gap-1.5">
            <input
              type="range"
              min={0}
              max={100}
              step={5}
              defaultValue={settings.topic_strictness}
              onPointerUp={(e) => update({ topic_strictness: Number((e.target as HTMLInputElement).value) })}
              onKeyUp={(e) => update({ topic_strictness: Number((e.target as HTMLInputElement).value) })}
              className="accent-accent"
              aria-label="Topic creation, from prefer existing topics to create new ones freely"
            />
            <div className="flex justify-between text-[13px] text-muted">
              <span>Prefer existing topics</span>
              <span>Create new ones freely</span>
            </div>
          </div>
        </Row>
      </Section>

      <Section
        title="Follow-up questions"
        description="After an entry is filed, Daybook can ask up to three short questions, once, when an answer would make the note more useful."
      >
        <Row label="Ask questions">
          <select
            className={select}
            value={settings.followups}
            onChange={(e) => update({ followups: e.target.value as Settings["followups"] })}
          >
            <option value="on">After any entry, when something's worth asking</option>
            <option value="long">Only after entries of 3 minutes or more</option>
            <option value="off">Never</option>
          </select>
        </Row>
        <Row label="Read them aloud" hint="Uses your computer's built-in voice. Nothing is sent anywhere.">
          <label className="flex items-center gap-2.5 pt-2 text-[15px]">
            <input
              type="checkbox"
              checked={settings.speak_questions}
              onChange={(e) => update({ speak_questions: e.target.checked })}
              className="h-[18px] w-[18px] accent-accent"
            />
            Read each question out loud when it comes up
          </label>
        </Row>
      </Section>

      <Section
        title="Rollups"
        description="Ticked ones are written for you, each as one Claude request, and only for periods with entries. You can also write one any time from the Rollups screen."
      >
        {(
          [
            ["weekly", "Weekly", "Sunday at 8 PM, for Monday to Sunday"],
            ["monthly", "Monthly", "On the 1st, for the month before"],
            ["daily", "Daily", "Every evening at 9 PM"],
          ] as const
        ).map(([key, label, hint]) => (
          <Row key={key} label={label}>
            <label className="flex items-center gap-2.5 text-[15px]">
              <input
                type="checkbox"
                checked={settings.rollups[key]}
                onChange={(e) => update({ rollups: { [key]: e.target.checked } })}
                className="h-[18px] w-[18px] accent-accent"
              />
              {hint}
            </label>
          </Row>
        ))}
      </Section>

      <VocabularySection />

      <Section
        title="Claude models"
        description="Which Claude model does each job. Cheaper models cost less per entry; see your usage below."
      >
        {(
          [
            ["correction", "Fixing names and terms"],
            ["understanding", "Summaries, to-dos and topics"],
            ["topics", "Topic summaries"],
            ["chat", "Chat answers"],
            ["rollups", "Rollups and tidy-up"],
          ] as const
        ).map(([task, label]) => (
          <Row key={task} label={label}>
            <select className={select} value={settings.models[task]} onChange={(e) => update({ models: { [task]: e.target.value } })}>
              {MODELS.map((m) => (
                <option key={m.id} value={m.id}>
                  {m.label}
                </option>
              ))}
            </select>
          </Row>
        ))}
        <UsageTable />
      </Section>

      <Section title="Storage" description="Everything Daybook keeps is in one folder on this computer.">
        <Row label="Data folder">
          <div className="flex flex-wrap items-center gap-3">
            <code className="rounded-lg bg-ground px-2.5 py-1.5 text-sm">{status?.data_dir}</code>
            <Button onClick={() => api.post("/api/open-data-folder")}>Open folder</Button>
          </div>
        </Row>
        <Row label="Trash" hint="Deleted entries, chats and to-dos wait in Trash until you empty it.">
          <a
            href="#/trash"
            className="flex h-10 items-center rounded-full border border-line bg-panel px-4 text-sm font-semibold text-ink no-underline hover:bg-hover hover:text-ink"
          >
            Open Trash
          </a>
        </Row>
        <Row label="Keep audio for" hint="Transcripts and notes are kept until you delete them.">
          <select
            className={select}
            value={settings.audio_retention_days}
            onChange={(e) => update({ audio_retention_days: Number(e.target.value) }, "Saved. Applies to new recordings.")}
          >
            {[14, 30, 60, 90, 180, 365].map((d) => (
              <option key={d} value={d}>
                {d} days
              </option>
            ))}
          </select>
        </Row>
        <Row label="Notes for Obsidian">
          <span className="text-[15px] text-body">
            Every entry and topic is also written as a Markdown file in the <code>notes</code> folder, with links between them. You
            can open that folder as an Obsidian vault.
          </span>
        </Row>
      </Section>
      <BackupSection settings={settings} onSettings={setSettings} />
      <p className="m-0 text-[13px] text-muted">Daybook {status?.version}</p>
    </>
  );
}

const select =
  "h-10 w-full max-w-[460px] rounded-xl border border-line bg-panel px-3 text-[15px] text-ink focus:border-accent";
const input = "h-10 rounded-xl border border-line bg-panel px-3 text-[15px] text-ink focus:border-accent";

function Section({ title, description, children }: { title: string; description?: string; children: ReactNode }) {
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

function Row({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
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

function HotkeyNote({ d }: { d: DesktopStatus }) {
  const mac = d.platform === "darwin";
  const text =
    d.hotkey === "ok"
      ? `Press ${d.hotkey_label} to start, and again to stop and save.${mac ? "" : " You'll hear a short sound each time."}`
      : d.hotkey === "in_use"
        ? `Another app is already using ${d.hotkey_label}. Pick a different shortcut.`
        : d.hotkey === "needs_permission"
          ? "macOS needs permission first: System Settings → Privacy & Security → Accessibility, then turn on Daybook and restart it."
          : d.hotkey === "unavailable"
            ? d.has_window
              ? "The shortcut couldn't be set up on this computer."
              : "The shortcut only works in the Daybook app window, not in a browser."
            : null;
  if (!text) return null;
  const bad = d.hotkey === "in_use" || d.hotkey === "needs_permission";
  return <p className={`m-0 text-[13px] leading-snug ${bad ? "text-danger" : "text-muted"}`}>{text}</p>;
}

function sizeText(bytes: number): string {
  if (bytes >= 1e9) return `${(bytes / 1e9).toFixed(1)} GB`;
  if (bytes >= 1e6) return `${Math.round(bytes / 1e6)} MB`;
  return `${Math.max(1, Math.round(bytes / 1e3))} KB`;
}

function BackupSection({ settings, onSettings }: { settings: Settings; onSettings: (s: Settings) => void }) {
  const [info, setInfo] = useState<BackupStatus | null>(null);
  const [folderText, setFolderText] = useState(settings.backup.folder ?? "");
  const [busy, setBusy] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const { confirm, toast } = useDialogs();
  const b = settings.backup;

  const load = () =>
    api.get<BackupStatus>("/api/backup").then((x) => {
      setInfo(x);
      setFolderText(x.settings.folder ?? "");
    });
  useEffect(() => {
    load();
  }, []);

  const save = async (patch: Partial<Settings["backup"]>, message = "Saved.") => {
    setProblem(null);
    try {
      onSettings(await api.patch<Settings>("/api/settings", { backup: patch }));
      toast(message);
      load();
    } catch (e) {
      setProblem(e instanceof ApiError ? e.message : String(e));
    }
  };

  const work = async (label: string, f: () => Promise<unknown>) => {
    setBusy(label);
    setProblem(null);
    try {
      await f();
    } catch (e) {
      setProblem(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(null);
      load();
    }
  };

  const restore = async (name: string, created: string) => {
    const ok = await confirm({
      title: `Restore the backup from ${longDate(created)}?`,
      body: `Daybook restarts and replaces your journal with this backup. Anything recorded or changed since ${longDate(created)} at ${clock(created)} won't be in it. Your current journal isn't deleted: it's moved to a "before restore" folder inside your data folder, so you can go back.`,
      confirmLabel: "Restore and restart",
      danger: true,
    });
    if (!ok) return;
    await work("Restoring", async () => {
      const r = await api.post<{ can_restart: boolean }>("/api/backup/restore", { name, confirm: true });
      if (r.can_restart) {
        toast("Restarting Daybook to restore the backup…");
        await api.post("/api/app/restart");
      }
    });
  };

  return (
    <Section
      title="Backup"
      description="A copy of your whole journal (entries, topics, notes, settings and, if you like, audio) saved as a zip file in a folder you choose, like an external drive or a synced folder. Your API key isn't included."
    >
      {problem && <p className="m-0 rounded-xl bg-danger-soft px-4 py-3 text-sm text-danger">{problem}</p>}
      {info?.restore_failed && !info.pending_restore && (
        <p className="m-0 rounded-xl bg-danger-soft px-4 py-3 text-sm text-danger">
          The last restore didn't happen, and your journal wasn't changed. {info.restore_failed.message}{" "}
          <button
            type="button"
            className="cursor-pointer border-0 bg-transparent p-0 font-semibold text-danger underline"
            onClick={() => work("Dismissing", () => api.post("/api/backup/restore/dismiss"))}
          >
            Dismiss
          </button>
        </p>
      )}
      {info?.pending_restore && (
        <p className="m-0 rounded-xl bg-accent-soft px-4 py-3 text-sm">
          A restore is waiting. It finishes the next time Daybook starts.{" "}
          <button
            type="button"
            className="cursor-pointer border-0 bg-transparent p-0 font-semibold text-accent hover:underline"
            onClick={() => work("Cancelling", () => api.post("/api/backup/restore/cancel"))}
          >
            Cancel the restore
          </button>
        </p>
      )}
      <Row label="Backup folder" hint="If it's a cloud-synced folder, your journal is stored with that service too.">
        <form
          className="flex flex-wrap items-center gap-2.5"
          onSubmit={(e) => {
            e.preventDefault();
            save({ folder: folderText.trim() || null });
          }}
        >
          <input
            className={`${input} min-w-[280px] flex-1`}
            value={folderText}
            placeholder="A folder on an external drive, a NAS or a synced folder"
            onChange={(e) => setFolderText(e.target.value)}
            aria-label="Backup folder"
          />
          {folderText.trim() !== (b.folder ?? "") && <Button type="submit">Save</Button>}
          {info?.can_browse && (
            <Button
              onClick={() =>
                work("Choosing", async () => {
                  const r = await api.post<{ folder: string | null }>("/api/backup/choose-folder");
                  if (r.folder) {
                    onSettings(await api.get<Settings>("/api/settings"));
                    toast("Saved.");
                  }
                })
              }
            >
              Choose…
            </Button>
          )}
        </form>
      </Row>
      <Row label="Back up automatically">
        <select className={select} value={b.every} onChange={(e) => save({ every: e.target.value as Settings["backup"]["every"] })} disabled={!b.folder}>
          <option value="off">Only when I press Back up now</option>
          <option value="daily">Every day</option>
          <option value="weekly">Every week</option>
        </select>
      </Row>
      <Row label="Keep" hint="Only Daybook's own backup files are ever removed.">
        <select className={select} value={b.keep} onChange={(e) => save({ keep: Number(e.target.value) })}>
          <option value={0}>Every backup</option>
          {[3, 5, 10, 30].map((n) => (
            <option key={n} value={n}>
              The newest {n}, removing older ones
            </option>
          ))}
        </select>
      </Row>
      <Row label="Audio" hint="Audio makes backups much bigger, about 15 MB per hour recorded.">
        <label className="flex items-center gap-2.5 pt-2 text-[15px]">
          <input type="checkbox" checked={b.include_audio} onChange={(e) => save({ include_audio: e.target.checked })} className="h-[18px] w-[18px] accent-accent" />
          Include recordings
        </label>
      </Row>
      <Row label="Backups">
        <div className="flex flex-col gap-3">
          <div className="flex flex-wrap items-center gap-3">
            <Button variant="primary" disabled={!b.folder || !!busy} onClick={() => work("Backing up", () => api.post("/api/backup/run").then(() => toast("Backed up.")))}>
              {busy === "Backing up" ? "Backing up…" : "Back up now"}
            </Button>
            <span className="text-[13px] text-muted">
              {info?.last_at ? `Last backup ${longDate(info.last_at)} at ${clock(info.last_at)}.` : "No backups yet."}
            </span>
          </div>
          {info?.last_error && <p className="m-0 text-[13px] text-danger">The last scheduled backup failed: {info.last_error}</p>}
          {info && info.backups.length > 0 && (
            <ul className="m-0 flex list-none flex-col gap-1 p-0">
              {info.backups.map((x) => (
                <li key={x.name} className="flex flex-wrap items-center justify-between gap-3 rounded-lg px-2 py-1.5 hover:bg-hover">
                  <span className="text-[15px]">
                    {longDate(x.created)} at {clock(x.created)} <span className="text-[13px] text-muted">· {sizeText(x.bytes)}</span>
                  </span>
                  <button
                    type="button"
                    disabled={!!busy}
                    onClick={() => restore(x.name, x.created)}
                    className="cursor-pointer border-0 bg-transparent p-0 text-sm font-semibold text-accent hover:underline disabled:opacity-60"
                  >
                    Restore…
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      </Row>
    </Section>
  );
}

function ApiKeySection({ status, onChange }: { status: Status | null; onChange: () => void }) {
  const [key, setKey] = useState("");
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const { confirm, toast } = useDialogs();

  const save = async () => {
    setBusy(true);
    setMessage(null);
    try {
      const res = await api.put<{ api_key: string; resumed: number }>("/api/api-key", { key });
      setKey("");
      const test = await api.post<{ ok: boolean; message: string }>("/api/api-key/test");
      setMessage({ ok: test.ok, text: test.ok ? `Saved. ${test.message}` : `Saved, but: ${test.message}` });
      if (res.resumed) toast(`${res.resumed} waiting ${res.resumed === 1 ? "entry is" : "entries are"} being processed now.`);
      onChange();
    } catch (e) {
      setMessage({ ok: false, text: e instanceof Error ? e.message : String(e) });
    } finally {
      setBusy(false);
    }
  };

  return (
    <Section
      title="Claude API key"
      description="Daybook sends transcript text (never audio) to Claude to fix names, summarize and file entries. The key is kept in your computer's secure credential store: Credential Manager on Windows, Keychain on a Mac."
    >
      <Row label="Key">
        {status?.api_key ? (
          <div className="flex flex-wrap items-center gap-3">
            <code className="rounded-lg bg-ground px-2.5 py-1.5 text-sm">{status.api_key}</code>
            <Button
              onClick={async () => {
                setBusy(true);
                const r = await api.post<{ ok: boolean; message: string }>("/api/api-key/test");
                setMessage({ ok: r.ok, text: r.message });
                setBusy(false);
              }}
              disabled={busy}
            >
              Test
            </Button>
            <Button
              variant="ghost"
              onClick={async () => {
                const ok = await confirm({
                  title: "Remove the API key?",
                  body: "New entries will be transcribed but won't be summarized or filed until you add a key again.",
                  confirmLabel: "Remove key",
                });
                if (!ok) return;
                await api.del("/api/api-key");
                setMessage(null);
                onChange();
              }}
            >
              Remove
            </Button>
          </div>
        ) : null}
        <form
          className={`flex flex-wrap gap-2.5 ${status?.api_key ? "mt-3" : ""}`}
          onSubmit={(e) => {
            e.preventDefault();
            if (key.trim()) save();
          }}
        >
          <input
            type="password"
            autoComplete="off"
            placeholder={status?.api_key ? "Paste a new key to replace it" : "Paste your key (starts with sk-ant-)"}
            value={key}
            onChange={(e) => setKey(e.target.value)}
            className={`${input} w-full max-w-[460px]`}
            aria-label="Claude API key"
          />
          <Button type="submit" variant="primary" disabled={busy || !key.trim()}>
            Save key
          </Button>
        </form>
        {message && <p className={`mt-2.5 mb-0 text-sm ${message.ok ? "text-good-ink" : "text-danger"}`}>{message.text}</p>}
        {!status?.api_key && (
          <p className="mt-2.5 mb-0 text-[13px] text-muted">
            Create a key at console.anthropic.com under API Keys. Usage is billed to that account.
          </p>
        )}
      </Row>
    </Section>
  );
}

function VocabularySection() {
  const [words, setWords] = useState<VocabWord[]>([]);
  const [term, setTerm] = useState("");
  const [sounds, setSounds] = useState("");
  const [note, setNote] = useState("");
  const [error, setError] = useState<string | null>(null);
  const { confirm } = useDialogs();

  const load = () => api.get<VocabWord[]>("/api/vocabulary").then(setWords);
  useEffect(() => {
    load();
  }, []);

  const add = async () => {
    setError(null);
    try {
      await api.post("/api/vocabulary", {
        term,
        note: note || null,
        sounds_like: sounds.split(",").map((s) => s.trim()).filter(Boolean),
      });
      setTerm("");
      setSounds("");
      setNote("");
      load();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  return (
    <Section
      title="Vocabulary"
      description="Names and terms the transcription might get wrong. After transcribing, Daybook fixes words that were misheard as one of these. People, places and projects from your topics are included automatically."
    >
      <form
        className="flex flex-wrap items-end gap-2.5"
        onSubmit={(e) => {
          e.preventDefault();
          if (term.trim()) add();
        }}
      >
        <label className="flex flex-col gap-1 text-[13px] font-semibold text-muted">
          Word or name
          <input className={`${input} w-[200px]`} value={term} onChange={(e) => setTerm(e.target.value)} placeholder="Northwind" />
        </label>
        <label className="flex flex-col gap-1 text-[13px] font-semibold text-muted">
          Often heard as (optional)
          <input className={`${input} w-[220px]`} value={sounds} onChange={(e) => setSounds(e.target.value)} placeholder="north wind, northwin" />
        </label>
        <label className="flex flex-col gap-1 text-[13px] font-semibold text-muted">
          Note (optional)
          <input className={`${input} w-[180px]`} value={note} onChange={(e) => setNote(e.target.value)} placeholder="client" />
        </label>
        <Button type="submit" variant="primary" disabled={!term.trim()}>
          Add
        </Button>
      </form>
      {error && <p className="m-0 text-sm text-danger">{error}</p>}
      {words.length > 0 ? (
        <ul className="m-0 flex list-none flex-col p-0">
          {words.map((w) => (
            <li key={w.id} className="flex items-center justify-between gap-4 border-t border-line-soft py-2.5 text-[15px]">
              <span>
                <span className="font-semibold">{w.term}</span>
                {w.note && <span className="text-muted"> ({w.note})</span>}
                {w.sounds_like.length > 0 && <span className="text-muted">, often heard as {w.sounds_like.join(", ")}</span>}
              </span>
              <button
                type="button"
                className="cursor-pointer border-0 bg-transparent text-sm font-semibold text-accent hover:underline"
                onClick={async () => {
                  const ok = await confirm({ title: `Remove "${w.term}" from your vocabulary?`, confirmLabel: "Remove" });
                  if (!ok) return;
                  await api.del(`/api/vocabulary/${w.id}`);
                  load();
                }}
              >
                Remove
              </button>
            </li>
          ))}
        </ul>
      ) : (
        <p className="m-0 text-sm text-muted">No words yet.</p>
      )}
    </Section>
  );
}

interface UsageRow {
  month: string;
  task: string;
  model: string;
  calls: number;
  input_tokens: number;
  output_tokens: number;
  cache_read_tokens: number;
}

function UsageTable() {
  const [rows, setRows] = useState<UsageRow[]>([]);
  useEffect(() => {
    api.get<UsageRow[]>("/api/usage").then(setRows);
  }, []);
  if (!rows.length) return <p className="m-0 text-sm text-muted">No Claude usage yet.</p>;
  const fmt = (n: number) => (n ?? 0).toLocaleString();
  return (
    <table className="w-full max-w-[760px] border-collapse text-sm">
      <caption className="pb-2 text-left text-[13px] text-muted">Claude usage by month (tokens)</caption>
      <thead>
        <tr className="text-left text-muted">
          <th className="py-1.5 pr-3 font-semibold">Month</th>
          <th className="py-1.5 pr-3 font-semibold">Job</th>
          <th className="py-1.5 pr-3 font-semibold">Model</th>
          <th className="py-1.5 pr-3 text-right font-semibold">Calls</th>
          <th className="py-1.5 pr-3 text-right font-semibold">Input</th>
          <th className="py-1.5 pr-3 text-right font-semibold">From cache</th>
          <th className="py-1.5 text-right font-semibold">Output</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((r) => (
          <tr key={`${r.month}-${r.task}-${r.model}`} className="border-t border-line-soft tabular-nums">
            <td className="py-1.5 pr-3">{r.month}</td>
            <td className="py-1.5 pr-3">{TASK_LABELS[r.task] ?? r.task}</td>
            <td className="py-1.5 pr-3">{r.model}</td>
            <td className="py-1.5 pr-3 text-right">{fmt(r.calls)}</td>
            <td className="py-1.5 pr-3 text-right">{fmt(r.input_tokens)}</td>
            <td className="py-1.5 pr-3 text-right">{fmt(r.cache_read_tokens)}</td>
            <td className="py-1.5 text-right">{fmt(r.output_tokens)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

const TASK_LABELS: Record<string, string> = {
  correction: "Fixing terms",
  understanding: "Summaries and topics",
  topic_summary: "Topic summaries",
  chat: "Chat",
  rollup: "Rollups",
  tidy_up: "Tidying topics",
};
