import { useEffect, useRef, useState } from "react";
import { api, ApiError, type EntryDetail, type Settings } from "../api";
import { useDialogs } from "../components/Confirm";
import { Button, MoodChip, Panel } from "../components/ui";
import { clock, duration } from "../format";
import { usePolled } from "../hooks";
import { entryHref, go } from "../router";
import { canSpeak, speak, stopSpeaking } from "../speak";

export default function FollowUpPage({ id }: { id: string }) {
  const { data: e, error, refresh } = usePolled(() => api.get<EntryDetail>(`/api/entries/${id}`), 60000);
  const { toast } = useDialogs();
  const [answer, setAnswer] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const finishing = useRef(false);
  const [speakOn, setSpeakOn] = useState<boolean | null>(null);

  useEffect(() => {
    api
      .get<Settings>("/api/settings")
      .then((x) => setSpeakOn(x.speak_questions))
      .catch(() => setSpeakOn(false));
    return stopSpeaking;
  }, []);

  const questions = e?.followups ?? [];
  const current = questions.find((q) => q.status === "open") ?? null;
  const position = current ? questions.indexOf(current) : questions.length;
  const next = current ? questions.slice(position + 1).find((q) => q.status === "open") : null;

  const finish = async () => {
    if (finishing.current) return;
    finishing.current = true;
    const r = await api.post<{ refiling: boolean }>(`/api/entries/${id}/followups/finish`);
    if (r.refiling) toast("Thanks. Daybook is updating the entry with your answers.");
    go(`entry/${id}`);
  };

  // Read each new question aloud, if that's turned on.
  const currentId = current?.id;
  useEffect(() => {
    if (speakOn && current) speak(current.question);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [currentId, speakOn]);

  // Once every question is answered or skipped, the round is over.
  useEffect(() => {
    if (e && questions.length > 0 && !current) finish();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [e, current]);

  if (error && !e) return <p className="text-danger">{error}</p>;
  if (!e) return null;
  if (questions.length === 0) {
    return (
      <Panel className="px-8 py-7">
        <p className="m-0 text-[15px]">
          Daybook has no questions about this entry. <a href={`#/entry/${id}`}>Open the entry</a>
        </p>
      </Panel>
    );
  }
  if (!current) return null;

  const send = async (body: { answer?: string; skip?: boolean }) => {
    setBusy(true);
    setProblem(null);
    try {
      await api.post(`/api/followups/${current.id}`, body);
      setAnswer("");
      refresh();
    } catch (err) {
      setProblem(err instanceof ApiError ? err.message : "Couldn't save that. Try again.");
    } finally {
      setBusy(false);
    }
  };

  const seg = current.start_s != null ? e.segments.find((s) => s.start_s === current.start_s)?.idx : undefined;

  return (
    <div className="flex flex-wrap items-start gap-7">
      <section aria-labelledby="q-h" className="flex min-w-0 flex-[3_1_560px] flex-col gap-[22px] rounded-[22px] bg-panel px-10 py-9">
        <div className="flex flex-wrap items-center justify-between gap-3 text-sm text-muted">
          <span>
            {e.source === "upload" ? "Voice memo" : "Recording"} from {clock(e.recorded_at)}, {duration(e.duration_s)}
          </span>
          <span className="flex items-center gap-2">
            {questions.map((q, i) => (
              <span key={q.id} className={`h-1.5 w-6 rounded-[3px] ${i <= position ? "bg-accent" : "bg-line"}`} />
            ))}
            <span className="ml-1">
              Question {position + 1} of {questions.length}
            </span>
          </span>
        </div>
        <div className="flex items-start gap-3">
          <h1 id="q-h" className="m-0 max-w-[30ch] font-serif text-[30px] leading-[1.3] font-medium tracking-[-0.01em]">
            {current.question}
          </h1>
          {canSpeak && (
            <button
              type="button"
              onClick={() => speak(current.question)}
              aria-label="Read the question aloud"
              title="Read the question aloud"
              className="mt-1.5 flex h-9 w-9 flex-none cursor-pointer items-center justify-center rounded-full border border-line bg-panel text-ink hover:bg-hover"
            >
              <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <path d="M11 5 6 9H3v6h3l5 4V5z" />
                <path d="M15.5 8.5a5 5 0 0 1 0 7" />
                <path d="M18.5 5.5a9 9 0 0 1 0 13" />
              </svg>
            </button>
          )}
        </div>
        {current.about && (
          <p className="m-0 text-sm text-muted">
            About “{current.about}”.{" "}
            <a href={entryHref(id, seg)} className="font-semibold">
              Show that part
            </a>
          </p>
        )}

        <VoiceAnswer
          key={current.id}
          onText={(text) => setAnswer((a) => (a.trim() ? `${a.trim()} ${text}` : text))}
          onError={setProblem}
        />

        <div className="flex flex-col gap-2">
          <label htmlFor="typed" className="text-sm font-semibold">
            Or type your answer
          </label>
          <textarea
            id="typed"
            rows={3}
            value={answer}
            onChange={(ev) => setAnswer(ev.target.value)}
            placeholder="Short answers are fine."
            className="box-border w-full resize-y rounded-xl border border-[#B9C3C5] px-4 py-3.5 font-serif text-base leading-normal text-ink"
          />
        </div>
        {problem && <p className="m-0 text-sm text-danger">{problem}</p>}

        <div className="flex flex-wrap items-center gap-3">
          <Button variant="primary" disabled={busy || !answer.trim()} onClick={() => send({ answer })}>
            Save answer
          </Button>
          <Button disabled={busy} onClick={() => send({ skip: true })}>
            Skip this question
          </Button>
          <button
            type="button"
            onClick={finish}
            className="ml-auto cursor-pointer border-0 bg-transparent px-1 py-2.5 text-[15px] font-semibold text-accent hover:text-accent-dark"
          >
            That's all for now
          </button>
        </div>

        {next && (
          <div className="border-t border-line-soft pt-[18px]">
            <div className="text-[13px] font-semibold text-muted">Next question</div>
            <p className="mt-1.5 mb-0 font-serif text-[17px] leading-normal text-muted">{next.question}</p>
          </div>
        )}
      </section>

      <aside aria-labelledby="draft-h" className="flex flex-[1_1_280px] flex-col gap-4 rounded-[22px] bg-sidebar px-[26px] py-[26px]">
        <h2 id="draft-h" className="m-0 text-[15px] font-semibold">
          What's been filed so far
        </h2>
        {e.title && <p className="m-0 font-semibold">{e.title}</p>}
        {e.summary && <p className="m-0 font-serif text-[15px] leading-relaxed text-[#2E3A40]">{e.summary}</p>}
        {e.topics.length > 0 && (
          <div className="flex flex-wrap gap-1.5 text-[13px]">
            {e.topics.map((t) => (
              <span key={t.id} className="rounded-full bg-panel px-2.5 py-1">
                {t.name}
              </span>
            ))}
          </div>
        )}
        {e.mood_label && <MoodChip valence={e.mood_valence} label={e.mood_label} />}
        <p className="m-0 border-t border-[#CDD5D4] pt-3.5 text-[13px] leading-normal text-[#46535A]">
          Daybook asks at most three questions per entry, in one round. Your answers are added to the entry. You can turn questions off or limit
          them to long entries in <a href="#/settings">Settings</a>.
        </p>
      </aside>
    </div>
  );
}

function VoiceAnswer({ onText, onError }: { onText: (text: string) => void; onError: (msg: string) => void }) {
  const [state, setState] = useState<"idle" | "recording" | "transcribing">("idle");
  const [elapsed, setElapsed] = useState(0);
  const started = useRef(0);

  useEffect(() => {
    if (state !== "recording") return;
    const t = window.setInterval(() => setElapsed((Date.now() - started.current) / 1000), 250);
    return () => window.clearInterval(t);
  }, [state]);

  // Don't leave the microphone open if you navigate away mid-answer.
  useEffect(() => () => void (state === "recording" && api.post("/api/recording/discard").catch(() => undefined)), [state]);

  const toggle = async () => {
    if (state === "idle") {
      stopSpeaking(); // so the microphone doesn't pick up the question being read
      try {
        await api.post("/api/followups/voice/start");
        started.current = Date.now();
        setElapsed(0);
        setState("recording");
      } catch (err) {
        onError(err instanceof ApiError ? err.message : "Couldn't start recording.");
      }
    } else if (state === "recording") {
      setState("transcribing");
      try {
        const r = await api.post<{ text: string }>("/api/followups/voice/stop");
        if (r.text) onText(r.text);
        else onError("Didn't catch anything. Try again, a little closer to the mic.");
      } catch (err) {
        onError(err instanceof ApiError ? err.message : "Couldn't transcribe your answer.");
      } finally {
        setState("idle");
      }
    }
  };

  const label = state === "recording" ? "Stop and transcribe" : state === "transcribing" ? "Transcribing your answer" : "Answer out loud";
  return (
    <div className="flex flex-wrap items-center gap-[18px] rounded-2xl bg-ground p-5">
      <button
        type="button"
        aria-label={label}
        onClick={toggle}
        disabled={state === "transcribing"}
        className={`flex h-[72px] w-[72px] flex-none cursor-pointer items-center justify-center rounded-full border-0 ${
          state === "recording" ? "bg-danger shadow-[0_0_0_8px_#F6DADA]" : "bg-accent shadow-[0_0_0_8px_#DCE3F8]"
        } disabled:cursor-default`}
      >
        {state === "transcribing" ? (
          <span className="h-7 w-7 rounded-full border-[3px] border-white border-t-transparent motion-safe:animate-spin" />
        ) : state === "recording" ? (
          <span className="h-6 w-6 rounded-[5px] bg-white" />
        ) : (
          <svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="#FFFFFF" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <rect x="9" y="3" width="6" height="11" rx="3" />
            <path d="M5 11a7 7 0 0 0 14 0" />
            <path d="M12 18v3" />
          </svg>
        )}
      </button>
      <div className="flex-[1_1_220px]">
        <div className="text-[17px] font-semibold">{label}</div>
        <div className="mt-0.5 text-sm text-[#46535A]">
          {state === "recording"
            ? `Recording, ${Math.floor(elapsed)} s. Click again when you're done.`
            : state === "transcribing"
              ? "This takes a few seconds. The text appears below so you can fix it before saving."
              : "Short answers are fine. Your words appear below so you can check them."}
        </div>
      </div>
    </div>
  );
}
