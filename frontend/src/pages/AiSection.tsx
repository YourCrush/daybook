import { useEffect, useState } from "react";
import { api, type LocalAi, type LocalModel, type Settings } from "../api";
import { useDialogs } from "../components/Confirm";
import { Section } from "../components/form";
import { Button } from "../components/ui";

const gb = (bytes: number) => `${(bytes / 1e9).toFixed(bytes < 9.95e9 ? 1 : 0)} GB`;

// Who writes the summaries, topics, to-dos and answers: Claude, or a model on this computer.
export function AiSection({ settings, onSettings }: { settings: Settings; onSettings: (s: Settings) => void }) {
  const [info, setInfo] = useState<LocalAi | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const { confirm, toast } = useDialogs();
  const local = settings.ai === "local";
  const downloading = !!info?.download;

  const load = () => api.get<LocalAi>("/api/local-ai").then(setInfo).catch(() => undefined);
  useEffect(() => {
    load();
  }, []);
  useEffect(() => {
    if (!downloading) return;
    const t = window.setInterval(load, 1000);
    return () => window.clearInterval(t);
  }, [downloading]);

  const attempt = async (f: () => Promise<unknown>) => {
    setProblem(null);
    try {
      await f();
    } catch (e) {
      setProblem(e instanceof Error ? e.message : String(e));
    }
    load();
  };

  const save = async (patch: Partial<Settings>) => onSettings(await api.patch<Settings>("/api/settings", patch));

  const useLocal = async () => {
    if (!info || local) return;
    const model =
      info.models.find((m) => m.installed && m.key === settings.local_model) ??
      info.models.find((m) => m.installed) ??
      info.models.find((m) => m.key === info.suggested)!;
    const ok = await confirm({
      title: "Run everything on this computer?",
      body: `From now on, nothing you record or write is sent to Claude. ${
        model.installed
          ? `Daybook will use ${model.label}, which is already downloaded.`
          : `Daybook downloads ${model.label} (${gb(model.bytes)}) once. New entries are transcribed right away and filed when the download is done.`
      } Expect summaries and answers to be less accurate than Claude's.`,
      confirmLabel: model.installed ? "Switch" : `Switch and download ${gb(model.bytes)}`,
    });
    if (!ok) return;
    await attempt(async () => {
      await save({ ai: "local", local_model: model.key });
      if (!model.installed) await api.post("/api/local-ai/download", { model: model.key });
    });
  };

  const useClaude = async () => {
    if (!local) return;
    const ok = await confirm({
      title: "Switch to Claude?",
      body: "From now on, the text of new entries is sent to Claude (never the audio), including any that are waiting. Chat answers and rollups can also send older entries, including ones you recorded while everything ran on this computer.",
      confirmLabel: "Switch to Claude",
    });
    if (ok) await attempt(() => save({ ai: "claude" }));
  };

  const remove = async (m: LocalModel) => {
    const inUse = local && m.key === settings.local_model;
    const ok = await confirm({
      title: `Remove ${m.label}?`,
      body: `This frees ${gb(m.bytes)}. Your journal isn't touched, and you can download the model again.${
        inUse ? " New entries will be transcribed, but not summarized or filed until you download a model or switch to Claude." : ""
      }`,
      confirmLabel: "Remove model",
    });
    if (ok)
      await attempt(async () => {
        const r = await api.del<{ freed_bytes: number }>(`/api/local-ai/models/${m.key}`);
        toast(`Removed. ${gb(r.freed_bytes)} is free again.`);
      });
  };

  const onDisk = info?.models.filter((m) => m.installed) ?? [];
  const hw = info?.hardware;

  return (
    <Section
      title="Who writes your notes"
      description="Speech is always transcribed on this computer. This is about the next step: summaries, topics, to-dos, mood, chat answers and rollups."
    >
      <div role="radiogroup" aria-label="Who writes your notes" className="grid gap-3 [grid-template-columns:repeat(auto-fit,minmax(280px,1fr))]">
        <Choice
          on={!local}
          title="Claude"
          onPick={useClaude}
          points={["The most accurate", "Transcript text is sent to Claude; audio never is", "Billed to your own API key, usually cents per entry"]}
        />
        <Choice
          on={local}
          title="On this computer"
          onPick={useLocal}
          disabled={!info || !info.supported}
          points={["Nothing you record or write leaves this computer", "Free, after one download of 5 to 14 GB", "Less accurate, and slow without a good graphics card"]}
        />
      </div>
      {info && !info.supported && (
        <p className="m-0 text-[13px] text-muted">Running on this computer isn't available for this type of processor.</p>
      )}
      {problem && <p className="m-0 rounded-xl bg-danger-soft px-4 py-3 text-sm text-danger">{problem}</p>}

      {local && info && (
        <div className="flex flex-col gap-3">
          <div>
            <h3 className="m-0 text-[15px] font-semibold">Model</h3>
            <p className="mt-0.5 mb-0 text-[13px] text-muted">
              {hw?.gpu ? `This computer has an ${hw.gpu} with ${hw.gpu_memory_gb} GB` : `This computer has ${hw?.memory_gb ?? "an unknown amount of"} GB of memory`}
              , so {info.models.find((m) => m.key === info.suggested)?.label} is a good fit. {gb(info.free_bytes)} of disk space is free.
            </p>
          </div>
          <ul className="m-0 flex list-none flex-col p-0">
            {info.models.map((m) => (
              <ModelRow
                key={m.key}
                m={m}
                info={info}
                inUse={m.key === settings.local_model}
                onUse={() => attempt(() => save({ local_model: m.key }))}
                onDownload={() =>
                  attempt(async () => {
                    await save({ local_model: m.key });
                    await api.post("/api/local-ai/download", { model: m.key });
                  })
                }
                onCancel={() => attempt(() => api.post("/api/local-ai/cancel"))}
                onRemove={() => remove(m)}
              />
            ))}
          </ul>
          <p className="m-0 text-[13px] text-muted">
            Gemma 4 is made by Google and free to use under the Apache 2.0 license. It runs with llama.cpp. Both are stored in your data
            folder and aren't part of backups.
          </p>
        </div>
      )}

      {!local && onDisk.length > 0 && (
        <p className="m-0 text-[13px] text-muted">
          {onDisk.map((m) => (
            <span key={m.key} className="mr-4">
              {m.label} is still on this computer ({gb(m.bytes)}).{" "}
              <TextButton onClick={() => remove(m)}>Remove</TextButton>
            </span>
          ))}
        </p>
      )}
    </Section>
  );
}

function Choice({
  on,
  title,
  points,
  onPick,
  disabled,
}: {
  on: boolean;
  title: string;
  points: string[];
  onPick: () => void;
  disabled?: boolean;
}) {
  return (
    <button
      type="button"
      role="radio"
      aria-checked={on}
      disabled={disabled}
      onClick={onPick}
      className={`flex cursor-pointer flex-col gap-2 rounded-xl border-2 px-5 py-4 text-left text-ink disabled:cursor-not-allowed disabled:opacity-60 ${
        on ? "border-accent bg-accent-soft" : "border-line bg-panel hover:bg-hover"
      }`}
    >
      <span className="flex items-center gap-2.5 text-base font-semibold">
        <span
          className={`box-border h-[18px] w-[18px] rounded-full ${on ? "border-[5px] border-accent" : "border-2 border-faint"}`}
          aria-hidden="true"
        />
        {title}
      </span>
      <span className="flex flex-col gap-1 pl-7 text-sm leading-snug text-body">
        {points.map((p) => (
          <span key={p}>{p}</span>
        ))}
      </span>
    </button>
  );
}

function ModelRow({
  m,
  info,
  inUse,
  onUse,
  onDownload,
  onCancel,
  onRemove,
}: {
  m: LocalModel;
  info: LocalAi;
  inUse: boolean;
  onUse: () => void;
  onDownload: () => void;
  onCancel: () => void;
  onRemove: () => void;
}) {
  const d = info.download?.model === m.key ? info.download : null;
  const error = info.error?.model === m.key ? info.error.message : null;
  const percent = d ? Math.floor((d.done / d.total) * 100) : 0;
  return (
    <li className="flex flex-col gap-2 border-t border-line-soft py-3.5">
      <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2">
        <div className="min-w-[260px] flex-1">
          <div className="text-[15px] font-semibold">
            {m.label}
            {inUse && m.installed && <span className="ml-2 rounded-full bg-accent-soft px-2.5 py-0.5 text-[13px] text-accent-dark">In use</span>}
          </div>
          <div className="text-[13px] leading-snug text-muted">
            {m.about} Needs {m.needs}.
          </div>
        </div>
        <span className="w-[64px] text-right text-sm text-muted tabular-nums">{gb(m.bytes)}</span>
        <div className="flex min-w-[190px] justify-end gap-2">
          {d ? (
            <Button onClick={onCancel}>Cancel</Button>
          ) : m.installed ? (
            <>
              {!inUse && <Button onClick={onUse}>Use</Button>}
              <Button variant="ghost" onClick={onRemove}>
                Remove
              </Button>
            </>
          ) : (
            <>
              {m.partial_bytes > 0 && (
                <Button variant="ghost" onClick={onCancel} disabled={!!info.download}>
                  Discard
                </Button>
              )}
              <Button variant={inUse ? "primary" : "secondary"} onClick={onDownload} disabled={!!info.download}>
                {m.partial_bytes > 0 ? "Resume download" : "Download"}
              </Button>
            </>
          )}
        </div>
      </div>
      {d && (
        <div className="flex flex-col gap-1">
          <div
            role="progressbar"
            aria-label={`Downloading ${m.label}`}
            aria-valuenow={percent}
            aria-valuemin={0}
            aria-valuemax={100}
            className="h-2 overflow-hidden rounded-full bg-ground"
          >
            <div className="h-full rounded-full bg-accent transition-[width]" style={{ width: `${percent}%` }} />
          </div>
          <span className="text-[13px] text-muted tabular-nums">
            {d.stage === "checking" ? "Checking the file…" : `${gb(d.done)} of ${gb(d.total)} (${percent}%). You can keep using Daybook.`}
          </span>
        </div>
      )}
      {error && <p className="m-0 text-[13px] text-danger">{error}</p>}
    </li>
  );
}

function TextButton({ children, onClick }: { children: string; onClick: () => void }) {
  return (
    <button type="button" onClick={onClick} className="cursor-pointer border-0 bg-transparent p-0 font-semibold text-accent hover:underline">
      {children}
    </button>
  );
}
