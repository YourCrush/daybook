import { useEffect, useState } from "react";
import { api, ApiError, type Settings } from "../api";
import { useDialogs } from "../components/Confirm";
import { Button, Panel, Spinner } from "../components/ui";
import { clock, isoToday, longDate } from "../format";
import { moodColor } from "../mood";
import { entryHref, go, href } from "../router";

interface RollupItem {
  id: number;
  kind: "daily" | "weekly" | "monthly" | "custom";
  start_date: string;
  end_date: string;
  title: string;
  created_at: string;
}

interface Rollup extends RollupItem {
  content: {
    short: string;
    by_topic: { topic: string; topic_id: number | null; text: string }[];
    mood_note: string;
    going_forward: string[];
  };
  entries: { id: string; title: string; recorded_at: string }[];
  mood_by_day: { date: string; valence: number | null; labels: string | null }[];
  mood_by_week: { start: string; end: string; valence: number | null }[];
  todos: { new: number; finished: number; still_open: string[] };
}

const GROUPS: { kind: RollupItem["kind"]; label: string }[] = [
  { kind: "weekly", label: "Weekly" },
  { kind: "monthly", label: "Monthly" },
  { kind: "daily", label: "Daily" },
  { kind: "custom", label: "Dates you picked" },
];

const PERIOD_WORD = { daily: "day", weekly: "week", monthly: "month", custom: "period" } as const;

export default function RollupsPage({ selectedId }: { selectedId: number | null }) {
  const [list, setList] = useState<RollupItem[] | null>(null);
  const [rollup, setRollup] = useState<Rollup | null>(null);
  const [settings, setSettings] = useState<Settings | null>(null);
  const [picking, setPicking] = useState(false);
  const [working, setWorking] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const { confirm } = useDialogs();

  const loadList = () => api.get<RollupItem[]>("/api/rollups").then(setList);
  useEffect(() => {
    loadList();
    api.get<Settings>("/api/settings").then(setSettings);
  }, []);

  const id = selectedId ?? list?.[0]?.id ?? null;
  useEffect(() => {
    if (id == null) return setRollup(null);
    api.get<Rollup>(`/api/rollups/${id}`).then(setRollup).catch(() => setRollup(null));
  }, [id]);

  const run = async (label: string, f: () => Promise<Rollup>) => {
    setWorking(label);
    setProblem(null);
    try {
      const r = await f();
      await loadList();
      go(href("rollups", { id: r.id }).slice(2));
      setRollup(r);
      setPicking(false);
    } catch (e) {
      setProblem(e instanceof ApiError ? e.message : "Couldn't write the rollup.");
    } finally {
      setWorking(null);
    }
  };

  const rewrite = async () => {
    if (!rollup) return;
    const ok = await confirm({
      title: "Write this rollup again?",
      body: "Daybook writes a fresh version from the entries as they are now. The current version moves to Trash, so you can get it back.",
      confirmLabel: "Rewrite",
    });
    if (ok) run("Rewriting", () => api.post<Rollup>(`/api/rollups/${rollup.id}/rewrite`));
  };

  return (
    <div className="flex flex-wrap items-start gap-6">
      <nav aria-labelledby="ru-h" className="flex flex-[1_1_230px] flex-col gap-1.5">
        <h1 id="ru-h" className="mt-0 mb-2.5 font-serif text-[32px] leading-[1.15] font-medium">
          Rollups
        </h1>
        <Button className="mb-3" onClick={() => setPicking((p) => !p)}>
          Write one for any dates
        </Button>
        {picking && <PickDates busy={!!working} onWrite={(start, end) => run("Writing", () => api.post<Rollup>("/api/rollups", { start, end }))} />}
        {list && list.length === 0 && (
          <p className="m-0 px-2.5 text-sm leading-normal text-muted">
            No rollups yet. The first weekly one is written Sunday evening, once you have entries that week.
          </p>
        )}
        {GROUPS.map((g) => {
          const items = (list ?? []).filter((r) => r.kind === g.kind);
          if (!items.length) return null;
          return (
            <div key={g.kind} className="mt-2.5 flex flex-col gap-1.5 first-of-type:mt-0">
              <div className="px-2.5 text-[13px] font-semibold text-muted">{g.label}</div>
              {items.map((r) => (
                <a
                  key={r.id}
                  href={href("rollups", { id: r.id })}
                  aria-current={r.id === id ? "page" : undefined}
                  className={`rounded-lg px-2.5 py-2 text-sm text-ink no-underline hover:bg-sidebar ${r.id === id ? "bg-panel font-semibold" : ""}`}
                >
                  {r.title}
                </a>
              ))}
            </div>
          );
        })}
        {settings && (
          <p className="mx-2.5 mt-3.5 mb-0 text-[13px] leading-normal text-[#46535A]">
            {scheduleText(settings.rollups)} <a href="#/settings">Change</a>
          </p>
        )}
      </nav>

      <div className="flex min-w-0 flex-[4_1_560px] flex-col gap-4">
        {problem && <p className="m-0 rounded-xl bg-danger-soft px-4 py-3 text-sm text-danger">{problem}</p>}
        {working && (
          <Panel className="flex items-center gap-3 px-6 py-4 text-[15px]">
            <Spinner />
            {working} the rollup. This takes up to a minute.
          </Panel>
        )}
        {rollup ? <RollupView r={rollup} onRewrite={rewrite} busy={!!working} /> : list && list.length > 0 ? null : null}
      </div>
    </div>
  );
}

function scheduleText(s: Settings["rollups"]): string {
  const parts = [];
  if (s.daily) parts.push("daily ones at 9 PM");
  if (s.weekly) parts.push("weekly ones Sunday at 8 PM");
  if (s.monthly) parts.push("monthly ones on the 1st");
  if (!parts.length) return "Rollups are only written when you ask.";
  const text = parts.length === 1 ? parts[0] : `${parts.slice(0, -1).join(", ")} and ${parts[parts.length - 1]}`;
  return `${text[0].toUpperCase()}${text.slice(1)} are written for you.`;
}

function PickDates({ busy, onWrite }: { busy: boolean; onWrite: (start: string, end: string) => void }) {
  const today = isoToday();
  const weekAgo = new Date(Date.now() - 6 * 86_400_000).toISOString().slice(0, 10);
  const [start, setStart] = useState(weekAgo);
  const [end, setEnd] = useState(today);
  const field = "h-9 rounded-lg border border-[#B9C3C5] bg-panel px-2 text-sm";
  return (
    <form
      className="mb-2 flex flex-col gap-2.5 rounded-xl bg-panel p-3.5"
      onSubmit={(e) => {
        e.preventDefault();
        onWrite(start, end);
      }}
    >
      <label className="flex items-center justify-between gap-2 text-sm font-semibold">
        From
        <input type="date" value={start} max={end} onChange={(e) => setStart(e.target.value)} className={field} />
      </label>
      <label className="flex items-center justify-between gap-2 text-sm font-semibold">
        To
        <input type="date" value={end} min={start} max={today} onChange={(e) => setEnd(e.target.value)} className={field} />
      </label>
      <Button type="submit" variant="primary" disabled={busy || !start || !end}>
        Write rollup
      </Button>
    </form>
  );
}

function RollupView({ r, onRewrite, busy }: { r: Rollup; onRewrite: () => void; busy: boolean }) {
  const word = PERIOD_WORD[r.kind];
  const c = r.content;
  const ask = `What happened between ${longDate(`${r.start_date}T12:00:00`)} and ${longDate(`${r.end_date}T12:00:00`)}?`;
  const sectionTitle = "m-0 text-[15px] font-semibold text-muted";
  return (
    <article className="flex flex-col gap-[26px] rounded-[20px] bg-panel px-10 pt-[34px] pb-[38px]">
      <header className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h2 className="m-0 font-serif text-[32px] leading-[1.2] font-medium tracking-[-0.01em]">{r.title}</h2>
          <p className="mt-1.5 mb-0 text-sm text-muted">
            Written {longDate(r.created_at)} at {clock(r.created_at)} from {r.entries.length} {r.entries.length === 1 ? "entry" : "entries"}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <a
            href={href("chat", { ask })}
            className="flex h-[38px] items-center rounded-full bg-ink px-3.5 text-sm font-semibold text-white no-underline hover:bg-[#2E3A40] hover:text-white"
          >
            Ask about this {word}
          </a>
          <Button onClick={onRewrite} disabled={busy}>
            Rewrite
          </Button>
        </div>
      </header>

      <section aria-labelledby="short-h">
        <h3 id="short-h" className={`${sectionTitle} mb-2`}>
          The {word} in short
        </h3>
        <p className="m-0 max-w-[64ch] font-serif text-[18px] leading-[1.65]">{c.short}</p>
      </section>

      {c.by_topic.length > 0 && (
        <section aria-labelledby="bt-h" className="flex flex-col gap-3.5">
          <h3 id="bt-h" className={sectionTitle}>
            By topic
          </h3>
          {c.by_topic.map((t, i) => (
            <div key={t.topic} className={`flex flex-wrap gap-x-[18px] gap-y-1 ${i < c.by_topic.length - 1 ? "border-b border-line-soft pb-3.5" : ""}`}>
              {t.topic_id ? (
                <a href={`#/topics?id=${t.topic_id}`} className="flex-[0_0_160px] text-[15px] font-semibold no-underline">
                  {t.topic}
                </a>
              ) : (
                <span className="flex-[0_0_160px] text-[15px] font-semibold">{t.topic}</span>
              )}
              <p className="m-0 min-w-[240px] flex-1 font-serif text-base leading-[1.6]">{t.text}</p>
            </div>
          ))}
        </section>
      )}

      <div className="flex flex-wrap gap-5">
        <section aria-labelledby="mw-h" className="flex-[1_1_280px] rounded-[14px] bg-ground px-5 py-[18px]">
          <h3 id="mw-h" className="mt-0 mb-3 text-[15px] font-semibold">
            {r.kind === "monthly" ? "Mood by week" : "Mood by day"}
          </h3>
          {r.kind === "monthly" ? (
            <div className="flex gap-1.5">
              {r.mood_by_week.map((w) => (
                <MoodCell key={w.start} valence={w.valence} label={`${new Date(`${w.start}T12:00:00`).toLocaleDateString([], { month: "short", day: "numeric" })}`} />
              ))}
            </div>
          ) : r.mood_by_day.length <= 14 ? (
            <div className="flex gap-1.5">
              {r.mood_by_day.map((d) => (
                <MoodCell
                  key={d.date}
                  valence={d.valence}
                  label={new Date(`${d.date}T12:00:00`).toLocaleDateString([], r.mood_by_day.length <= 7 ? { weekday: "short" } : { day: "numeric" })}
                  detail={d.labels}
                />
              ))}
            </div>
          ) : (
            <div className="flex flex-wrap gap-1">
              {r.mood_by_day.map((d) => (
                <span
                  key={d.date}
                  role="img"
                  aria-label={`${d.date}: ${d.labels ?? "no entries"}`}
                  title={`${d.date}: ${d.labels ?? "no entries"}`}
                  className="h-4 w-4 rounded"
                  style={d.valence == null ? { border: "1.5px dashed #A9B4B7" } : { background: moodColor(d.valence) }}
                />
              ))}
            </div>
          )}
          <p className="mt-3 mb-0 text-sm leading-normal text-[#2E3A40]">{c.mood_note}</p>
        </section>
        <section aria-labelledby="tdw-h" className="flex-[1_1_280px] rounded-[14px] bg-ground px-5 py-[18px]">
          <h3 id="tdw-h" className="mt-0 mb-2 text-[15px] font-semibold">
            To-dos
          </h3>
          <p className="mt-0 mb-2.5 text-sm text-[#2E3A40]">
            {r.todos.new} new, {r.todos.finished} finished.
          </p>
          {r.todos.still_open.length > 0 && (
            <ul className="m-0 pl-[18px] text-sm leading-[1.6] text-[#2E3A40]">
              {r.todos.still_open.map((t) => (
                <li key={t}>Still open: {t}</li>
              ))}
            </ul>
          )}
        </section>
      </div>

      {c.going_forward.length > 0 && (
        <section aria-labelledby="open-h">
          <h3 id="open-h" className={`${sectionTitle} mb-2`}>
            Going into the next {word}
          </h3>
          <ul className="m-0 pl-5 font-serif text-base leading-[1.65]">
            {c.going_forward.map((g) => (
              <li key={g}>{g}</li>
            ))}
          </ul>
        </section>
      )}

      {r.entries.length > 0 && (
        <p className="m-0 border-t border-line-soft pt-[18px] text-sm text-[#46535A]">
          Built from{" "}
          {r.entries.slice(0, 4).map((e, i, shown) => (
            <span key={e.id}>
              <a href={entryHref(e.id)}>{e.title}</a>
              {i < shown.length - 1 ? (i === shown.length - 2 && r.entries.length <= 4 ? " and " : ", ") : ""}
            </span>
          ))}
          {r.entries.length > 4 ? ` and ${r.entries.length - 4} more ${r.entries.length - 4 === 1 ? "entry" : "entries"}` : ""}.
        </p>
      )}
    </article>
  );
}

function MoodCell({ valence, label, detail }: { valence: number | null; label: string; detail?: string | null }) {
  const desc = valence == null ? "no entries" : detail ?? `mood ${valence}`;
  return (
    <div className="flex flex-1 flex-col items-center gap-1.5 text-xs text-[#46535A]">
      <span
        role="img"
        aria-label={`${label}: ${desc}`}
        title={desc}
        className="box-border h-[26px] w-full rounded-md"
        style={valence == null ? { border: "1.5px dashed #A9B4B7" } : { background: moodColor(valence) }}
      />
      {label}
    </div>
  );
}
