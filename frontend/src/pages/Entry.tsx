import { Fragment, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { api, type EntryDetail, type VocabSuggestion } from "../api";
import { useDialogs } from "../components/Confirm";
import { ProcessingSteps } from "../components/ProcessingSteps";
import { Button, Chip, MoodChip, Panel, Waveform } from "../components/ui";
import { clock, duration, longDate, timestamp } from "../format";
import { usePolled } from "../hooks";
import { go } from "../router";
import { TodoCheck } from "../components/Todo";
import { EntryProblem } from "./Today";

const UNFINISHED = new Set(["queued", "transcribing", "correcting", "understanding"]);

export default function EntryPage({ id, segment = null }: { id: string; segment?: number | null }) {
  const [polling, setPolling] = useState(true);
  const { data: e, error, refresh, setData } = usePolled(() => api.get<EntryDetail>(`/api/entries/${id}`), 2000, polling);
  const [editing, setEditing] = useState(false);
  const [vocabOffers, setVocabOffers] = useState<VocabSuggestion[]>([]);
  const { confirm, toast } = useDialogs();

  useEffect(() => {
    if (e) setPolling(UNFINISHED.has(e.status));
  }, [e]);

  if (error && !e) return <p className="text-danger">{error}</p>;
  if (!e) return null;

  const when = new Date(e.recorded_at);
  const trash = async () => {
    const ok = await confirm({
      title: "Move this entry to Trash?",
      body: "It disappears from Today and your topics, but nothing is deleted. You can undo this right away.",
      confirmLabel: "Move to Trash",
    });
    if (!ok) return;
    await api.del(`/api/entries/${e.id}`);
    toast("Entry moved to Trash.", {
      label: "Undo",
      run: async () => {
        await api.post(`/api/entries/${e.id}/restore`);
        go(`entry/${e.id}`);
      },
    });
    go("today");
  };

  return (
    <>
      <nav aria-label="Breadcrumb" className="-mt-2 text-sm text-muted">
        <a href="#/today" className="font-semibold">
          Today
        </a>
        <span aria-hidden="true" className="mx-2">
          /
        </span>
        <span>{clock(e.recorded_at)} entry</span>
      </nav>

      {e.deleted_at && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-[14px] bg-warn-soft px-5 py-3.5 text-[15px] text-warn-ink">
          <span>This entry is in Trash.</span>
          <Button
            onClick={async () => {
              await api.post(`/api/entries/${e.id}/restore`);
              refresh();
            }}
          >
            Restore it
          </Button>
        </div>
      )}

      {editing ? (
        <EditEntry
          e={e}
          onCancel={() => setEditing(false)}
          onSaved={async (updated, transcriptChanged) => {
            setData(updated);
            setEditing(false);
            setVocabOffers(updated.vocabulary_suggestions ?? []);
            if (transcriptChanged) {
              const ok = await confirm({
                title: "Update the summary and topics?",
                body: "Your transcript edits are saved. Daybook can rewrite the summary, to-dos and topics from the edited transcript. To-dos you've edited or ticked off are kept.",
                confirmLabel: "Update from transcript",
              });
              if (ok) {
                await api.post(`/api/entries/${e.id}/refile`);
                setPolling(true);
                refresh();
              }
            }
          }}
        />
      ) : (
        <>
          <header className="flex flex-wrap items-start justify-between gap-x-6 gap-y-4">
            <div className="flex min-w-[320px] flex-[1_1_520px] flex-col gap-2.5">
              <h1 className="m-0 max-w-[24ch] font-serif text-[34px] leading-[1.2] font-medium tracking-[-0.01em]">
                {e.title ?? (e.source === "upload" ? "Voice memo" : "Recording")}
              </h1>
              <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-sm text-muted">
                <span>
                  {longDate(e.recorded_at)} at {clock(e.recorded_at)}
                </span>
                <span>
                  {duration(e.duration_s)}
                  {e.source === "upload" ? `, from ${e.original_filename ?? "a voice memo"}` : ", recorded at your desk"}
                </span>
                {e.status === "done" && <MoodChip valence={e.mood_valence} label={e.mood_label} showValue />}
              </div>
            </div>
            <div className="flex flex-wrap gap-2.5">
              {e.segments.length > 0 && <Button onClick={() => setEditing(true)}>Edit note</Button>}
              {!e.deleted_at && (
                <Button variant="ghost" onClick={trash}>
                  Move to Trash
                </Button>
              )}
            </div>
          </header>

          {vocabOffers.length > 0 && <VocabOffers offers={vocabOffers} onDone={(o) => setVocabOffers((all) => all.filter((x) => x !== o))} />}

          {e.status === "done" && e.followups.some((f) => f.status === "open") && (
            <div className="flex flex-wrap items-center justify-between gap-3 rounded-[14px] bg-accent-soft px-5 py-3.5 text-[15px] text-accent-dark">
              <span>
                Daybook has {e.followups.filter((f) => f.status === "open").length === 1 ? "a question" : `${e.followups.filter((f) => f.status === "open").length} questions`} about
                this entry.
              </span>
              <Button variant="primary" onClick={() => go(`followup/${e.id}`)}>
                Answer {e.followups.filter((f) => f.status === "open").length === 1 ? "it" : "them"}
              </Button>
            </div>
          )}

          {e.status !== "done" && (
            <Panel className="flex flex-col gap-3 px-[30px] py-[22px]">
              <ProcessingSteps status={e.status} failedStage={e.failed_stage} />
              <EntryProblem e={e} onRetry={() => { setPolling(true); refresh(); }} />
            </Panel>
          )}

          <div className="flex flex-wrap items-start gap-6">
            <article className="flex min-w-0 flex-[3_1_560px] flex-col gap-5">
              {e.summary && (
                <Panel label="Summary" className="px-[30px] py-[26px]">
                  <h2 className="mt-0 mb-2.5 text-[15px] font-semibold text-muted">Summary</h2>
                  <p className="m-0 max-w-[62ch] font-serif text-lg leading-[1.65]">{e.summary}</p>
                  {e.key_points.length > 0 && (
                    <ul className="mt-4 mb-0 max-w-[62ch] list-disc pl-5 font-serif text-base leading-[1.6] text-[#2E3A40]">
                      {e.key_points.map((p, i) => (
                        <li key={i}>{p}</li>
                      ))}
                    </ul>
                  )}
                </Panel>
              )}
              {e.followups.some((f) => f.status === "answered") && (
                <Panel className="px-[30px] py-[22px]">
                  <h2 className="mt-0 mb-3 text-[15px] font-semibold text-muted">Follow-up questions</h2>
                  <dl className="m-0 flex flex-col gap-3.5">
                    {e.followups
                      .filter((f) => f.status === "answered")
                      .map((f) => (
                        <div key={f.id}>
                          <dt className="text-[15px] font-semibold">{f.question}</dt>
                          <dd className="m-0 mt-1 font-serif text-base leading-relaxed">{f.answer}</dd>
                        </div>
                      ))}
                  </dl>
                </Panel>
              )}
              {(e.segments.length > 0 || e.transcript) && <Transcript e={e} target={segment} />}
            </article>

            <aside className="flex min-w-[260px] flex-[1_1_280px] flex-col gap-5">
              {e.topics.length > 0 && (
                <Panel className="px-6 py-[22px]">
                  <h2 className="mt-0 mb-3 text-[15px] font-semibold">Filed under</h2>
                  <div className="flex flex-col text-[15px]">
                    {e.topics
                      .filter((t) => t.kind !== "person")
                      .map((t, i, all) => (
                        <a
                          key={t.id}
                          href={`#/topics?id=${t.id}`}
                          className={`flex justify-between gap-3 py-[9px] text-ink no-underline hover:text-accent ${i < all.length - 1 ? "border-b border-line-soft" : ""}`}
                        >
                          <span>
                            {t.parent && <span className="text-muted">{t.parent} / </span>}
                            {t.name}
                          </span>
                          <span className="flex-none text-[13px] text-muted">
                            {t.entry_count} {t.entry_count === 1 ? "entry" : "entries"}
                          </span>
                        </a>
                      ))}
                  </div>
                  {e.topics.some((t) => t.kind === "person") && (
                    <div className="mt-3.5 flex flex-wrap gap-1.5">
                      {e.topics
                        .filter((t) => t.kind === "person")
                        .map((t) => (
                          <Chip key={t.id} href={`#/topics?id=${t.id}`}>
                            {t.name}
                          </Chip>
                        ))}
                    </div>
                  )}
                </Panel>
              )}
              {e.todos.length > 0 && (
                <Panel className="px-6 py-[22px]">
                  <h2 className="mt-0 mb-3.5 text-[15px] font-semibold">To-dos from this entry</h2>
                  <div className="flex flex-col gap-3">
                    {e.todos.map((t) => (
                      <TodoCheck key={t.id} todo={t} onChange={refresh} showSource={false} />
                    ))}
                  </div>
                </Panel>
              )}
              {e.related.length > 0 && (
                <Panel className="px-6 py-[22px]">
                  <h2 className="mt-0 mb-3 text-[15px] font-semibold">Related entries</h2>
                  <div className="flex flex-col gap-3 text-[15px] leading-[1.4]">
                    {e.related.map((r) => (
                      <a key={r.id} href={`#/entry/${r.id}`} className="no-underline">
                        <span className="block text-[13px] text-muted">{longDate(r.recorded_at)}</span>
                        {r.title}
                      </a>
                    ))}
                  </div>
                </Panel>
              )}
              <p className="m-0 px-1.5 text-[13px] leading-normal text-muted">
                {e.audio_deleted_at
                  ? "The audio for this entry has been removed under your retention setting. The transcript and note stay."
                  : e.audio_expires_at
                    ? `The audio for this entry will be deleted on ${new Date(e.audio_expires_at).toLocaleDateString([], { month: "long", day: "numeric", year: "numeric" })}. The transcript and note stay.`
                    : null}
              </p>
              <span className="sr-only">{when.toISOString()}</span>
            </aside>
          </div>
        </>
      )}
    </>
  );
}

// ---- transcript with click-to-play ------------------------------------------------

function Transcript({ e, target }: { e: EntryDetail; target: number | null }) {
  const audio = useRef<HTMLAudioElement>(null);
  const targetRef = useRef<HTMLParagraphElement>(null);
  const [playing, setPlaying] = useState(false);
  const [time, setTime] = useState(0);
  const total = e.duration_s ?? 0;

  // Opened from a search result or chat citation: show that line, cued up to play.
  useEffect(() => {
    if (target == null) return;
    targetRef.current?.scrollIntoView({ block: "center", behavior: "smooth" });
    const start = e.segments.find((s) => s.idx === target)?.start_s;
    if (start != null && audio.current) {
      audio.current.currentTime = Math.max(0, start - 0.15);
      setTime(start);
    }
    // Only when the target changes, not on every poll.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [target]);

  const seek = (seconds: number) => {
    const a = audio.current;
    if (!a) return;
    a.currentTime = Math.max(0, seconds - 0.15);
    a.play();
  };

  const current = useMemo(
    () => (playing || time > 0 ? e.segments.findIndex((s) => s.start_s != null && s.end_s != null && time >= s.start_s - 0.2 && time <= s.end_s + 0.4) : -1),
    [time, playing, e.segments],
  );

  return (
    <Panel label="Transcript" className="overflow-hidden">
      <div className="flex flex-wrap items-center justify-between gap-3 px-[30px] pt-[22px]">
        <h2 className="m-0 text-[15px] font-semibold text-muted">Transcript</h2>
      </div>
      {e.has_audio && (
        <div className="mx-[30px] mt-4 flex items-center gap-4 rounded-xl bg-ground px-4 py-3">
          <button
            type="button"
            aria-label={playing ? "Pause" : "Play"}
            onClick={() => (playing ? audio.current?.pause() : audio.current?.play())}
            className="flex h-10 w-10 flex-none cursor-pointer items-center justify-center rounded-full border-0 bg-accent hover:bg-accent-dark"
          >
            {playing ? (
              <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">
                <rect x="3" y="2" width="3.5" height="12" rx="1" fill="#FFFFFF" />
                <rect x="9.5" y="2" width="3.5" height="12" rx="1" fill="#FFFFFF" />
              </svg>
            ) : (
              <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">
                <path d="M4 2.5v11l9.5-5.5z" fill="#FFFFFF" />
              </svg>
            )}
          </button>
          <div className="h-9 min-w-0 flex-1">
            <Waveform peaks={e.waveform} color="#2443C8" bars={80} progress={total ? time / total : 0} onSeek={(f) => seek(f * total)} />
          </div>
          <span className="flex-none text-[13px] tabular-nums text-[#46535A]">
            {timestamp(time)} / {timestamp(total)}
          </span>
          <audio
            ref={audio}
            src={api.audioUrl(e.id)}
            preload="metadata"
            onPlay={() => setPlaying(true)}
            onPause={() => setPlaying(false)}
            onEnded={() => setPlaying(false)}
            onTimeUpdate={(ev) => setTime(ev.currentTarget.currentTime)}
          />
        </div>
      )}
      <div className="flex flex-col gap-1 px-[18px] pt-4 pb-2 font-serif text-base leading-[1.7]">
        {e.segments.length > 0 ? (
          e.segments.map((s, i) => (
            <p
              key={s.idx}
              ref={s.idx === target ? targetRef : undefined}
              className={`m-0 flex gap-3.5 rounded-[10px] px-3 py-2 ${
                i === current ? "bg-accent-soft" : s.idx === target && !playing ? "bg-[#FFF3CF]" : ""
              }`}
            >
              {s.start_s != null && e.has_audio ? (
                <button
                  type="button"
                  onClick={() => seek(s.start_s!)}
                  className={`w-10 flex-none cursor-pointer border-0 bg-transparent p-0 pt-[3px] text-left font-sans text-[13px] text-accent hover:underline ${i === current ? "font-bold" : ""}`}
                  aria-label={`Play from ${timestamp(s.start_s)}`}
                >
                  {timestamp(s.start_s)}
                </button>
              ) : (
                <span className="w-10 flex-none pt-[3px] font-sans text-[13px] text-muted">{timestamp(s.start_s)}</span>
              )}
              <span>{markCorrections(s.text, e.corrections)}</span>
            </p>
          ))
        ) : (
          <p className="m-0 px-3 py-2">{e.transcript}</p>
        )}
      </div>
      {e.corrections.length > 0 && (
        <div className="border-t border-line-soft px-[30px] pt-3 pb-[22px] text-[13px] text-muted">
          Underlined words were corrected using your vocabulary. Hover one to see what was heard.
        </div>
      )}
    </Panel>
  );
}

function markCorrections(text: string, corrections: EntryDetail["corrections"]): ReactNode {
  if (!corrections.length) return text;
  const terms = [...new Set(corrections.map((c) => c.corrected))].sort((a, b) => b.length - a.length);
  const pattern = new RegExp(`(${terms.map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|")})`, "g");
  return text.split(pattern).map((part, i) => {
    const c = corrections.find((x) => x.corrected === part);
    return c ? (
      <span key={i} className="fix" title={`Heard as "${c.heard}". Fixed from your vocabulary.`}>
        {part}
      </span>
    ) : (
      <Fragment key={i}>{part}</Fragment>
    );
  });
}

// ---- editing -------------------------------------------------------------------

function EditEntry({ e, onCancel, onSaved }: { e: EntryDetail; onCancel: () => void; onSaved: (e: EntryDetail, transcriptChanged: boolean) => void }) {
  const [title, setTitle] = useState(e.title ?? "");
  const [summary, setSummary] = useState(e.summary ?? "");
  const [segments, setSegments] = useState(e.segments.map((s) => ({ idx: s.idx, text: s.text })));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const save = async () => {
    setSaving(true);
    setError(null);
    const changedSegs = segments.filter((s, i) => s.text !== e.segments[i].text);
    try {
      const updated = await api.patch<EntryDetail>(`/api/entries/${e.id}`, {
        title: e.title !== null && title !== e.title ? title : undefined,
        summary: e.summary !== null && summary !== e.summary ? summary : undefined,
        segments: changedSegs.length ? changedSegs : undefined,
      });
      onSaved(updated, changedSegs.length > 0 && e.status === "done");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  };

  const field = "w-full rounded-xl border border-line bg-panel px-3.5 py-2.5 font-serif text-ink focus:border-accent";
  return (
    <div className="flex flex-col gap-5">
      <div className="flex items-center justify-between gap-4">
        <h1 className="m-0 text-2xl font-semibold">Edit note</h1>
        <div className="flex gap-2.5">
          <Button onClick={onCancel}>Cancel</Button>
          <Button variant="primary" onClick={save} disabled={saving}>
            {saving ? "Saving…" : "Save changes"}
          </Button>
        </div>
      </div>
      {error && <p className="m-0 text-danger">{error}</p>}
      {e.title !== null && (
        <Panel className="flex flex-col gap-4 px-[30px] py-6">
          <label className="flex flex-col gap-1.5 text-sm font-semibold text-muted">
            Title
            <input className={`${field} text-xl`} value={title} onChange={(ev) => setTitle(ev.target.value)} />
          </label>
          <label className="flex flex-col gap-1.5 text-sm font-semibold text-muted">
            Summary
            <textarea className={`${field} text-base leading-relaxed`} rows={4} value={summary} onChange={(ev) => setSummary(ev.target.value)} />
          </label>
        </Panel>
      )}
      <Panel className="flex flex-col gap-2 px-[30px] py-6">
        <h2 className="mt-0 mb-1 text-[15px] font-semibold text-muted">Transcript</h2>
        <p className="mt-0 mb-2 text-[13px] text-muted">Fix any words that were heard wrong. Timings stay attached to each sentence.</p>
        {segments.map((s, i) => (
          <div key={s.idx} className="flex gap-3.5">
            <span className="w-10 flex-none pt-3 text-[13px] text-muted">{timestamp(e.segments[i].start_s)}</span>
            <textarea
              className={`${field} text-base leading-relaxed`}
              rows={Math.max(2, Math.ceil(s.text.length / 90))}
              value={s.text}
              onChange={(ev) => setSegments((all) => all.map((x, j) => (j === i ? { ...x, text: ev.target.value } : x)))}
            />
          </div>
        ))}
      </Panel>
    </div>
  );
}

function VocabOffers({ offers, onDone }: { offers: VocabSuggestion[]; onDone: (o: VocabSuggestion) => void }) {
  const { toast } = useDialogs();
  return (
    <Panel className="flex flex-col gap-3 px-6 py-5" label="Vocabulary suggestions">
      <div>
        <h2 className="m-0 text-[15px] font-semibold">Teach Daybook these words?</h2>
        <p className="mt-1 mb-0 text-sm text-muted">
          You corrected what the transcriber heard. Adding a word to your vocabulary helps Daybook get it right next time.
        </p>
      </div>
      {offers.map((o) => (
        <div key={`${o.heard}>${o.corrected}`} className="flex flex-wrap items-center justify-between gap-3 border-t border-line-soft pt-3 text-[15px]">
          <span>
            “{o.heard}” should be <strong>{o.corrected}</strong>
            {o.known_term && <span className="text-muted"> (already in your vocabulary; this adds how it sounds)</span>}
          </span>
          <span className="flex gap-2">
            <Button
              variant="primary"
              onClick={async () => {
                await api.post("/api/vocabulary/learn", { heard: o.heard, corrected: o.corrected });
                toast(`Added “${o.corrected}” to your vocabulary.`);
                onDone(o);
              }}
            >
              Add to vocabulary
            </Button>
            <Button onClick={() => onDone(o)}>No thanks</Button>
          </span>
        </div>
      ))}
    </Panel>
  );
}
