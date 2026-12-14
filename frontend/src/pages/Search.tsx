import { useEffect, useRef, useState, type ReactNode } from "react";
import { api, type SearchResponse, type TopicListItem } from "../api";
import { MoodChip, Panel, Spinner } from "../components/ui";
import { clock, longDate } from "../format";
import { entryHref, href } from "../router";

const WHEN = [
  { value: "", label: "Any time" },
  { value: "30", label: "Last 30 days" },
  { value: "90", label: "Last 90 days" },
  { value: "365", label: "Last year" },
];
const MOODS = [
  { value: "", label: "Any mood" },
  { value: "low", label: "Low" },
  { value: "neutral", label: "Neutral" },
  { value: "high", label: "High" },
];

const selectCls = "h-[38px] rounded-full border border-[#C3CBCD] bg-panel px-2.5 text-sm text-ink";

export default function SearchPage({ params }: { params: URLSearchParams }) {
  const q = params.get("q") ?? "";
  const exact = params.get("exact") === "1";
  const days = params.get("days") ?? "";
  const topic = params.get("topic") ?? "";
  const mood = params.get("mood") ?? "";
  const todos = params.get("todos") === "1";

  const [text, setText] = useState(q);
  const [data, setData] = useState<SearchResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [topics, setTopics] = useState<TopicListItem[]>([]);
  const input = useRef<HTMLInputElement>(null);

  const update = (patch: Record<string, string | boolean>) => {
    const next = { q, exact: exact ? "1" : "", days, topic, mood, todos: todos ? "1" : "", ...patch };
    // Replace rather than push, so Back leaves the page instead of undoing each keystroke.
    window.location.replace(href("search", next));
  };

  useEffect(() => {
    api.get<TopicListItem[]>("/api/topics").then(setTopics).catch(() => undefined);
    // Start loading the search model now, so the first search doesn't wait for it.
    api.post("/api/search/warm").catch(() => undefined);
    input.current?.focus();
  }, []);

  useEffect(() => setText(q), [q]);

  // Search as you type, after a short pause.
  useEffect(() => {
    if (text === q) return;
    const id = window.setTimeout(() => update({ q: text.trim() }), 350);
    return () => window.clearTimeout(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [text]);

  useEffect(() => {
    if (!q.trim()) {
      setData(null);
      return;
    }
    let cancelled = false;
    setLoading(true);
    const query = new URLSearchParams({ q });
    if (exact) query.set("exact", "true");
    if (days) query.set("days", days);
    if (topic) query.set("topic_id", topic);
    if (mood) query.set("mood", mood);
    if (todos) query.set("has_todos", "true");
    api
      .get<SearchResponse>(`/api/search?${query}`)
      .then((r) => {
        if (!cancelled) {
          setData(r);
          setError(null);
        }
      })
      .catch((e) => !cancelled && setError(e.message))
      .finally(() => !cancelled && setLoading(false));
    return () => {
      cancelled = true;
    };
  }, [q, exact, days, topic, mood, todos]);

  const results = data?.results ?? [];
  const filtered = Boolean(days || topic || mood || todos);

  return (
    <>
      <h1 className="m-0 font-serif text-[40px] leading-[1.15] font-medium tracking-[-0.015em]">Search</h1>

      <form
        onSubmit={(ev) => {
          ev.preventDefault();
          update({ q: text.trim() });
        }}
      >
        <label className="flex h-[60px] items-center gap-3 rounded-full border-[1.5px] border-accent bg-panel px-[22px]">
          <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#2443C8" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
            <circle cx="11" cy="11" r="7" />
            <path d="M20 20l-4-4" />
          </svg>
          <span className="sr-only">Search your notes</span>
          <input
            ref={input}
            type="search"
            value={text}
            onChange={(ev) => setText(ev.target.value)}
            placeholder="Search your notes"
            className="min-w-0 flex-1 border-0 bg-transparent text-xl text-ink outline-none placeholder:text-faint"
          />
          {loading && <Spinner />}
        </label>
      </form>

      <div className="flex flex-wrap items-center gap-x-3.5 gap-y-2.5 text-sm">
        <label className="flex items-center gap-1.5 text-[#46535A]">
          When
          <select value={days} onChange={(ev) => update({ days: ev.target.value })} className={selectCls}>
            {WHEN.map((w) => (
              <option key={w.value} value={w.value}>
                {w.label}
              </option>
            ))}
          </select>
        </label>
        <label className="flex items-center gap-1.5 text-[#46535A]">
          Topic
          <select value={topic} onChange={(ev) => update({ topic: ev.target.value })} className={`${selectCls} max-w-[220px]`}>
            <option value="">Any topic</option>
            {topics
              .filter((t) => t.kind !== "person")
              .map((t) => (
                <option key={t.id} value={t.id}>
                  {t.parent ? `${t.parent} / ${t.name}` : t.name}
                </option>
              ))}
            {topics.some((t) => t.kind === "person") && (
              <optgroup label="People">
                {topics
                  .filter((t) => t.kind === "person")
                  .map((t) => (
                    <option key={t.id} value={t.id}>
                      {t.name}
                    </option>
                  ))}
              </optgroup>
            )}
          </select>
        </label>
        <label className="flex items-center gap-1.5 text-[#46535A]">
          Mood
          <select value={mood} onChange={(ev) => update({ mood: ev.target.value })} className={selectCls}>
            {MOODS.map((m) => (
              <option key={m.value} value={m.value}>
                {m.label}
              </option>
            ))}
          </select>
        </label>
        <label className="flex h-[38px] items-center gap-2 rounded-full border border-[#C3CBCD] bg-panel px-3 text-ink">
          <input
            type="checkbox"
            checked={todos}
            onChange={(ev) => update({ todos: ev.target.checked })}
            className="m-0 h-4 w-4 accent-accent"
          />
          Has to-dos
        </label>
        <Toggle
          label="Match"
          value={exact ? "exact" : "all"}
          options={[
            { value: "all", label: "Words and meaning" },
            { value: "exact", label: "Exact words only" },
          ]}
          onChange={(v) => update({ exact: v === "exact" })}
          className="ml-auto"
        />
      </div>

      {!q.trim() ? (
        <Panel className="px-[26px] py-[22px] text-[15px] leading-relaxed text-body">
          Search finds entries that use your words, and with <strong>Words and meaning</strong> on, entries that talk about the
          same thing in other words. Try a person, a project, or something like “when I felt stuck”.
        </Panel>
      ) : (
        <div className="flex flex-wrap items-start gap-5">
          <section aria-labelledby="res-h" className="min-w-0 flex-[3_1_560px] overflow-hidden rounded-[18px] bg-panel">
            <h2 id="res-h" className="m-0 px-[26px] pt-5 pb-3.5 text-[15px] font-semibold text-[#46535A]">
              {error
                ? error
                : !data || data.query !== q
                  ? "Searching…"
                  : results.length === 0
                    ? `Nothing matches “${q}”${filtered ? " with these filters" : ""}.`
                    : `${results.length} ${results.length === 1 ? "entry mentions" : "entries mention"} “${q}”${exact ? "" : " or something like it"}`}
            </h2>
            {data?.query === q && results.length === 0 && !error && (
              <p className="m-0 border-t border-line-soft px-[26px] py-4 text-[15px] text-muted">
                {exact
                  ? "Try other words, or switch to Words and meaning to find entries that say it differently."
                  : filtered
                    ? "Try clearing a filter."
                    : "Try other words."}
              </p>
            )}
            {data?.query === q &&
              results.map((r) => (
                <a
                  key={r.id}
                  href={entryHref(r.id, r.segment)}
                  className="block border-t border-line-soft px-[26px] py-[18px] text-ink no-underline hover:bg-hover hover:text-ink"
                >
                  <div className="flex flex-wrap justify-between gap-2 text-[13px] text-muted">
                    <span>
                      {longDate(r.recorded_at)}, {clock(r.recorded_at)}
                    </span>
                    {r.match === "word" ? (
                      <span>Matches the word</span>
                    ) : (
                      <span className="font-semibold text-accent-dark">Similar meaning</span>
                    )}
                  </div>
                  <h3 className="mt-1 mb-1.5 font-serif text-[19px] font-medium">{r.title ?? r.original_filename ?? "Untitled entry"}</h3>
                  <p className="m-0 font-serif text-[15px] leading-[1.6] text-[#2E3A40]">“{highlight(r.snippet)}”</p>
                  {(r.topics.length > 0 || r.mood_label) && (
                    <div className="mt-2.5 flex flex-wrap gap-1.5 text-[13px]">
                      {r.topics.map((t) => (
                        <span key={t.id} className="rounded-full bg-ground px-2.5 py-[3px]">
                          {t.name}
                        </span>
                      ))}
                      <MoodChip valence={r.mood_valence} label={r.mood_label} />
                    </div>
                  )}
                </a>
              ))}
          </section>

          <aside className="flex flex-[1_1_280px] flex-col gap-5">
            {data && data.topics.length > 0 && (
              <Panel className="px-6 py-[22px]" label="Matching topics">
                <h2 className="mt-0 mb-3 text-[15px] font-semibold">Matching topics</h2>
                {data.topics.map((t, i) => (
                  <a
                    key={t.id}
                    href={`#/topics?id=${t.id}`}
                    className={`flex justify-between py-[9px] text-[15px] text-ink no-underline hover:text-accent ${i < data.topics.length - 1 ? "border-b border-line-soft" : ""}`}
                  >
                    <span>{t.name}</span>
                    <span className="text-[13px] text-muted">
                      {t.entry_count} {t.entry_count === 1 ? "entry" : "entries"}
                    </span>
                  </a>
                ))}
              </Panel>
            )}
            <section aria-labelledby="ask-h" className="rounded-[18px] bg-sidebar px-6 py-[22px]">
              <h2 id="ask-h" className="mt-0 mb-2 text-[15px] font-semibold">
                Want an answer instead of a list?
              </h2>
              <p className="mt-0 mb-3.5 text-sm leading-normal text-body">
                Chat reads your entries and answers in plain English, with links back to the lines it used.
              </p>
              <a
                href={href("chat", { ask: q })}
                className="inline-flex h-10 items-center rounded-full bg-ink px-4 text-sm font-semibold text-white no-underline hover:bg-[#2b3a42] hover:text-white"
              >
                Ask about “{q.length > 28 ? `${q.slice(0, 26)}…` : q}”
              </a>
            </section>
          </aside>
        </div>
      )}
    </>
  );
}

function highlight(snippet: string): ReactNode {
  return snippet.split(/(\u0002[^\u0003]*\u0003)/).map((part, i) =>
    part.startsWith("\u0002") ? (
      <mark key={i} className="rounded-[3px] bg-[#FFE7A8] px-0.5 text-inherit">
        {part.slice(1, -1)}
      </mark>
    ) : (
      part
    ),
  );
}

export function Toggle({
  label,
  value,
  options,
  onChange,
  className = "",
}: {
  label: string;
  value: string;
  options: { value: string; label: string }[];
  onChange: (value: string) => void;
  className?: string;
}) {
  return (
    <div role="group" aria-label={label} className={`flex rounded-full border border-line bg-panel p-[3px] text-sm ${className}`}>
      {options.map((o) => (
        <button
          key={o.value}
          type="button"
          aria-pressed={value === o.value}
          onClick={() => onChange(o.value)}
          className={`h-8 cursor-pointer rounded-full border-0 px-3.5 ${
            value === o.value ? "bg-ink font-semibold text-white" : "bg-transparent text-ink hover:bg-hover"
          }`}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}
