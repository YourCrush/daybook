import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "../api";
import { MoodChip, Panel } from "../components/ui";
import { longDate } from "../format";
import { moodColor, signed } from "../mood";
import { entryHref, go } from "../router";
import { Toggle } from "./Search";

interface MoodEntry {
  id: string;
  recorded_at: string;
  local_date: string;
  title: string | null;
  valence: number;
  label: string | null;
}

interface MoodData {
  since: string;
  days: number;
  entries: MoodEntry[];
  summary: string;
  better: { id: number; name: string; count: number; of: number }[];
  harder: { id: number; name: string; count: number; of: number }[];
  better_count: number;
  harder_count: number;
  labels: { label: string; count: number }[];
}

const RANGES = [
  { value: "28", label: "4 weeks" },
  { value: "91", label: "3 months" },
  { value: "365", label: "Year" },
];

const DAY = 86_400_000;
const dayStart = (iso: string) => new Date(`${iso.slice(0, 10)}T00:00:00`).getTime();

export default function MoodPage() {
  const [days, setDays] = useState(() => localStorage.getItem("daybook-mood-days") ?? "28");
  const [data, setData] = useState<MoodData | null>(null);
  const [table, setTable] = useState(false);

  useEffect(() => {
    localStorage.setItem("daybook-mood-days", days);
    api.get<MoodData>(`/api/mood?days=${days}`).then(setData);
  }, [days]);

  return (
    <>
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div className="min-w-0 flex-[1_1_520px]">
          <h1 className="m-0 font-serif text-[40px] leading-[1.15] font-medium tracking-[-0.015em]">Mood</h1>
          <p className="mt-2 mb-0 max-w-[64ch] font-serif text-[18px] leading-normal text-body">{data?.summary ?? " "}</p>
        </div>
        <Toggle label="Range" value={days} options={RANGES} onChange={setDays} />
      </header>

      <Panel className="flex flex-col gap-3 px-6 pt-5 pb-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="m-0 text-[15px] font-semibold">How each entry felt</h2>
          <button
            type="button"
            onClick={() => setTable((t) => !t)}
            className="cursor-pointer border-0 bg-transparent p-0 text-sm font-semibold text-accent hover:text-accent-dark"
          >
            {table ? "Show as a chart" : "Show as a table"}
          </button>
        </div>
        {!data ? (
          <div className="h-[300px]" />
        ) : data.entries.length === 0 ? (
          <p className="my-10 text-center text-[15px] text-muted">No entries in this range yet. Each entry's mood shows up here once it's filed.</p>
        ) : table ? (
          <MoodTable entries={data.entries} />
        ) : (
          <MoodChart data={data} />
        )}
      </Panel>

      {data && data.entries.length > 0 && (
        <div className="flex flex-wrap gap-5">
          <TopicCard
            title="Often on your better days"
            empty={data.better_count < 2 ? "Not enough good days in this range to see a pattern." : "Nothing stands out yet."}
            topics={data.better}
          />
          <TopicCard
            title="Often on your harder days"
            empty={data.harder_count < 2 ? "Not enough harder days in this range to see a pattern." : "Nothing stands out yet."}
            topics={data.harder}
          />
          <Panel className="flex-[1_1_280px] px-6 py-5">
            <h2 className="mt-0 mb-3 text-[15px] font-semibold">Words that came up</h2>
            {data.labels.length === 0 ? (
              <p className="m-0 text-sm text-muted">No mood words yet.</p>
            ) : (
              <div className="flex flex-wrap gap-1.5 text-sm">
                {data.labels.map((l) => (
                  <span key={l.label} className="rounded-full bg-ground px-3 py-1">
                    {l.label} <span className="text-muted">{l.count}</span>
                  </span>
                ))}
              </div>
            )}
          </Panel>
        </div>
      )}
    </>
  );
}

function TopicCard({ title, topics, empty }: { title: string; topics: MoodData["better"]; empty: string }) {
  return (
    <Panel className="flex-[1_1_280px] px-6 py-5">
      <h2 className="mt-0 mb-3 text-[15px] font-semibold">{title}</h2>
      {topics.length === 0 ? (
        <p className="m-0 text-sm text-muted">{empty}</p>
      ) : (
        <div className="flex flex-col">
          {topics.map((t, i) => (
            <a
              key={t.id}
              href={`#/topics?id=${t.id}`}
              className={`flex justify-between gap-3 py-2 text-[15px] text-ink no-underline hover:text-accent ${
                i < topics.length - 1 ? "border-b border-line-soft" : ""
              }`}
            >
              {t.name}
              <span className="text-[13px] text-muted">
                {t.count} of {t.of}
              </span>
            </a>
          ))}
        </div>
      )}
    </Panel>
  );
}

function MoodChart({ data }: { data: MoodData }) {
  const box = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(800);
  const [hover, setHover] = useState<MoodEntry | null>(null);
  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setWidth(el.clientWidth));
    ro.observe(el);
    setWidth(el.clientWidth);
    return () => ro.disconnect();
  }, []);

  const height = 300;
  const pad = { l: 64, r: 16, t: 14, b: 30 };
  const t0 = dayStart(data.since);
  const t1 = dayStart(new Date().toISOString()) + DAY;
  const x = (iso: string) => pad.l + ((new Date(iso).getTime() - t0) / (t1 - t0)) * (width - pad.l - pad.r);
  const y = (v: number) => pad.t + ((2 - v) / 4) * (height - pad.t - pad.b);

  // Trailing 7-day average, one point per day that has entries.
  const average = useMemo(() => {
    const byDay = new Map<string, number[]>();
    for (const e of data.entries) byDay.set(e.local_date, [...(byDay.get(e.local_date) ?? []), e.valence]);
    return [...byDay.keys()].sort().map((d) => {
      const t = dayStart(d);
      const window = data.entries.filter((e) => {
        const te = dayStart(e.local_date);
        return te <= t && te > t - 7 * DAY;
      });
      return { date: `${d}T12:00:00`, v: window.reduce((s, e) => s + e.valence, 0) / window.length };
    });
  }, [data.entries]);

  const ticks = useMemo(() => {
    const step = data.days <= 31 ? 7 : data.days <= 92 ? 14 : 61;
    const out: string[] = [];
    for (let t = t0; t < t1; t += step * DAY) out.push(new Date(t).toISOString());
    return out;
  }, [data.days, t0, t1]);

  const path = average.map((p, i) => `${i ? "L" : "M"}${x(p.date).toFixed(1)},${y(p.v).toFixed(1)}`).join(" ");

  return (
    <div ref={box} className="relative">
      <svg width={width} height={height} role="img" aria-label="Mood of each entry over time, with a 7-day average line">
        {[2, 0, -2].map((v) => (
          <g key={v}>
            <line x1={pad.l} x2={width - pad.r} y1={y(v)} y2={y(v)} stroke={v === 0 ? "#C3CBCD" : "#E3E8E7"} strokeWidth={1} />
            <text x={pad.l - 12} y={y(v) + 4} textAnchor="end" fontSize={12} fill="#56636B">
              {v === 2 ? "High" : v === 0 ? "Neutral" : "Low"}
            </text>
          </g>
        ))}
        {ticks.map((t) => (
          <text key={t} x={x(t)} y={height - 8} textAnchor="middle" fontSize={12} fill="#56636B">
            {new Date(t).toLocaleDateString([], { month: "short", day: "numeric" })}
          </text>
        ))}
        {average.length > 1 && <path d={path} fill="none" stroke="#46535A" strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />}
        {data.entries.map((e) => (
          <g
            key={e.id}
            className="cursor-pointer"
            onMouseEnter={() => setHover(e)}
            onMouseLeave={() => setHover((h) => (h === e ? null : h))}
            onClick={() => go(`entry/${e.id}`)}
          >
            <circle cx={x(e.recorded_at)} cy={y(e.valence)} r={12} fill="transparent" />
            <circle cx={x(e.recorded_at)} cy={y(e.valence)} r={hover === e ? 7 : 5.5} fill={moodColor(e.valence)} stroke="#FFFFFF" strokeWidth={2} />
          </g>
        ))}
      </svg>
      {average.length > 1 && (
        <div className="mt-1 flex flex-wrap items-center gap-x-5 gap-y-1 pl-16 text-xs text-muted">
          <span className="flex items-center gap-1.5">
            <span className="inline-block h-0.5 w-5 rounded bg-[#46535A]" aria-hidden="true" />
            7-day average
          </span>
          <span>Dots are entries:</span>
          {([
            [-2, "Low"],
            [0, "Neutral"],
            [2, "High"],
          ] as const).map(([v, label]) => (
            <span key={v} className="flex items-center gap-1.5">
              <span className="inline-block h-2.5 w-2.5 rounded-full" style={{ background: moodColor(v) }} aria-hidden="true" />
              {label}
            </span>
          ))}
        </div>
      )}
      {hover && (
        <div
          className="pointer-events-none absolute z-10 max-w-[260px] rounded-xl bg-ink px-3.5 py-2.5 text-[13px] leading-snug text-white shadow-lg"
          style={{
            left: Math.min(Math.max(x(hover.recorded_at) - 130, 0), width - 260),
            top: y(hover.valence) > height / 2 ? y(hover.valence) - 86 : y(hover.valence) + 16,
          }}
        >
          <div className="text-[#C9D2D4]">{longDate(hover.recorded_at)}</div>
          <div className="font-semibold">{hover.title ?? "Untitled entry"}</div>
          <div>
            {hover.label ?? "No mood label"} ({signed(hover.valence)})
          </div>
        </div>
      )}
    </div>
  );
}

function MoodTable({ entries }: { entries: MoodEntry[] }) {
  return (
    <div className="max-h-[420px] overflow-auto">
      <table className="w-full border-separate border-spacing-0 text-[15px]">
        <thead className="sticky top-0 bg-panel">
          <tr className="text-left text-[13px] text-[#46535A]">
            <th scope="col" className="border-b border-line-soft py-2 pr-4 font-semibold">
              Date
            </th>
            <th scope="col" className="border-b border-line-soft py-2 pr-4 font-semibold">
              Entry
            </th>
            <th scope="col" className="border-b border-line-soft py-2 font-semibold">
              Mood
            </th>
          </tr>
        </thead>
        <tbody>
          {[...entries].reverse().map((e) => (
            <tr key={e.id}>
              <td className="border-b border-line-soft py-2 pr-4 whitespace-nowrap text-muted">{longDate(e.recorded_at)}</td>
              <td className="border-b border-line-soft py-2 pr-4">
                <a href={entryHref(e.id)}>{e.title ?? "Untitled entry"}</a>
              </td>
              <td className="border-b border-line-soft py-2">
                <MoodChip valence={e.valence} label={e.label} showValue />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
