import { forceCenter, forceCollide, forceLink, forceManyBody, forceSimulation, forceX, forceY, type SimulationNodeDatum } from "d3-force";
import { useEffect, useMemo, useRef, useState } from "react";
import { api, ApiError, type TopicDetail, type TopicGraph, type TopicListItem } from "../api";
import { useDialogs } from "../components/Confirm";
import { Button, MoodChip, Panel, Spinner } from "../components/ui";
import { longDate, relativeDay } from "../format";
import { entryHref, go, href } from "../router";
import { Toggle } from "./Search";

const KIND_LABEL: Record<string, string> = { person: "Person", place: "Place", project: "Project" };

export default function TopicsPage({ selectedId, view }: { selectedId: number | null; view: "graph" | "tree" }) {
  const [days, setDays] = useState<string>(() => localStorage.getItem("daybook-topics-days") ?? "90");
  const [graph, setGraph] = useState<TopicGraph | null>(null);
  const [version, setVersion] = useState(0);

  useEffect(() => {
    localStorage.setItem("daybook-topics-days", days);
    api.get<TopicGraph>(`/api/topics/graph${days ? `?days=${days}` : ""}`).then(setGraph).catch(() => undefined);
  }, [days, version]);

  const select = (id: number | null, nextView = view) =>
    go(href("topics", { id: id ?? undefined, view: nextView === "tree" ? "tree" : undefined }).slice(2));

  const topicCount = graph?.nodes.length ?? 0;

  return (
    <>
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="m-0 font-serif text-[40px] leading-[1.15] font-medium tracking-[-0.015em]">Topics</h1>
          <p className="mt-1.5 mb-0 text-[15px] text-muted">
            {!graph
              ? " "
              : topicCount === 0
                ? days
                  ? "No topics in this period."
                  : "No topics yet."
                : `${topicCount} ${topicCount === 1 ? "topic" : "topics"} from ${graph.entry_count} ${graph.entry_count === 1 ? "entry" : "entries"}${
                    graph.first_date ? ` since ${longDate(graph.first_date).replace(/^\w+, /, "")}` : ""
                  }.`}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2.5">
          <a
            href="#/tidy"
            className="flex h-[38px] items-center rounded-full border border-line bg-panel px-3.5 text-sm font-semibold text-ink no-underline hover:bg-hover hover:text-ink"
          >
            Tidy up
          </a>
          <Toggle
            label="View"
            value={view}
            options={[
              { value: "graph", label: "Graph" },
              { value: "tree", label: "Tree" },
            ]}
            onChange={(v) => select(selectedId, v as "graph" | "tree")}
          />
          <label className="text-sm text-[#46535A]">
            Showing
            <select
              value={days}
              onChange={(ev) => setDays(ev.target.value)}
              className="ml-1.5 h-10 rounded-full border border-line bg-panel px-2.5 text-sm text-ink"
            >
              <option value="30">Last 30 days</option>
              <option value="90">Last 90 days</option>
              <option value="365">Last year</option>
              <option value="">All time</option>
            </select>
          </label>
        </div>
      </header>

      <div className="flex flex-wrap items-start gap-5">
        <div className="min-w-0 flex-[3_1_560px]">
          {graph && topicCount === 0 ? (
            <Panel className="px-7 py-6 text-[15px] leading-relaxed text-body">
              {days
                ? "Nothing was filed in this period. Choose a longer period above."
                : "Topics appear here as Daybook files your entries: projects, people, places and themes, linked by how they come up together."}
            </Panel>
          ) : view === "graph" ? (
            <GraphView graph={graph} selectedId={selectedId} onSelect={(id) => select(id)} />
          ) : (
            <TreeView graph={graph} selectedId={selectedId} onSelect={(id) => select(id)} />
          )}
        </div>
        <aside className="flex-[2_1_340px]">
          {selectedId != null ? (
            <TopicPanel key={selectedId} id={selectedId} onChanged={() => setVersion((v) => v + 1)} onSelect={(id) => select(id)} />
          ) : (
            <Panel className="px-7 py-6 text-[15px] leading-relaxed text-body">
              Pick a topic to see what you've said about it: a running summary, every mention, and the topics it's linked to.
            </Panel>
          )}
        </aside>
      </div>
    </>
  );
}

// ---- graph ----------------------------------------------------------------------

type Pos = Record<number, { x: number; y: number }>;
type Saved = Record<string, [number, number]>;

interface SimNode extends SimulationNodeDatum {
  id: number;
}

interface GraphNode {
  id: number;
  item: TopicListItem;
  r: number;
  hub: boolean;
}

/** Lay out the graph. Topics with a saved spot stay there; the rest settle around them. */
function runLayout(graph: TopicGraph, saved: Saved | null): Pos {
  const nodes: SimNode[] = graph.nodes.map((n) => {
    const s = saved?.[n.id];
    return s ? { id: n.id, x: s[0], y: s[1], fx: s[0], fy: s[1] } : { id: n.id };
  });
  const ids = new Set(nodes.map((n) => n.id));
  const links = graph.edges.filter((e) => ids.has(e.source) && ids.has(e.target)).map((e) => ({ ...e }));
  const radius = (id: number) => {
    const t = graph.nodes.find((n) => n.id === id)!;
    return nodeRadius(t);
  };
  const labelHalfWidth = (id: number) => (graph.nodes.find((n) => n.id === id)!.name.length * 7.2) / 2;
  forceSimulation(nodes)
    .force(
      "link",
      forceLink<SimNode, (typeof links)[number] & { source: number | SimNode; target: number | SimNode }>(links)
        .id((d) => d.id)
        .distance((l) => (l.kind === "parent" ? 70 : 130))
        .strength((l) => (l.kind === "parent" ? 0.7 : Math.min(0.25, 0.05 * l.weight))),
    )
    .force("charge", forceManyBody().strength(-320))
    // Room for the dot and for its name underneath, so labels don't pile up.
    .force("collide", forceCollide<SimNode>().radius((d) => Math.max(radius(d.id) + 26, labelHalfWidth(d.id) + 8)))
    .force("x", forceX().strength(0.04))
    .force("y", forceY().strength(0.06))
    .force("center", saved ? null : forceCenter(0, 0))
    .stop()
    .tick(400);
  return Object.fromEntries(nodes.map((n) => [n.id, { x: n.x ?? 0, y: n.y ?? 0 }]));
}

function nodeRadius(item: TopicListItem): number {
  return Math.min(26, 6 + 3.2 * Math.sqrt(Math.max(item.recent_count, item.entry_count ? 1 : 0)));
}

function boundsOf(pos: Pos) {
  const pts = Object.values(pos);
  if (!pts.length) return { x0: -100, x1: 100, y0: -100, y1: 100 };
  const xs = pts.map((p) => p.x);
  const ys = pts.map((p) => p.y);
  return { x0: Math.min(...xs) - 80, x1: Math.max(...xs) + 80, y0: Math.min(...ys) - 40, y1: Math.max(...ys) + 40 };
}

const samePos = (a: Pos, b: Pos) =>
  Object.keys(a).length === Object.keys(b).length &&
  Object.entries(a).every(([id, p]) => b[Number(id)] && Math.abs(b[Number(id)].x - p.x) < 0.5 && Math.abs(b[Number(id)].y - p.y) < 0.5);

function GraphView({ graph, selectedId, onSelect }: { graph: TopicGraph | null; selectedId: number | null; onSelect: (id: number) => void }) {
  const box = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState({ w: 760, h: 660 });
  const [zoom, setZoom] = useState(1);
  const [pan, setPan] = useState({ x: 0, y: 0 });
  const [find, setFind] = useState("");
  const [saved, setSaved] = useState<Saved | null | undefined>(undefined); // undefined while loading
  const [pos, setPos] = useState<Pos>({});
  const [frame, setFrame] = useState(boundsOf({}));
  const [saving, setSaving] = useState(false);
  const { confirm, toast } = useDialogs();
  const panDrag = useRef<{ x: number; y: number; px: number; py: number } | null>(null);
  const nodeDrag = useRef<{ id: number; x: number; y: number; nx: number; ny: number; moved: boolean } | null>(null);

  useEffect(() => {
    api
      .get<{ value: Saved | null }>("/api/ui-state/graph_layout")
      .then((r) => setSaved(r.value))
      .catch(() => setSaved(null));
  }, []);

  // The default layout: your saved one if there is one, otherwise automatic.
  const base = useMemo(() => (graph && saved !== undefined ? runLayout(graph, saved) : null), [graph, saved]);

  const nodes: GraphNode[] = useMemo(() => {
    if (!graph) return [];
    const parents = new Set(graph.nodes.map((n) => n.parent_id).filter(Boolean));
    return graph.nodes.map((item) => ({ id: item.id, item, hub: parents.has(item.id), r: nodeRadius(item) }));
  }, [graph]);

  const resetView = () => {
    if (!base) return;
    setPos(base);
    setFrame(boundsOf(base));
    setZoom(1);
    setPan({ x: 0, y: 0 });
  };
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(resetView, [base]);

  // The panel only exists once there's a layout; measure it from then on.
  const ready = base != null;
  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const measure = () => setSize({ w: el.clientWidth, h: el.clientHeight });
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, [ready]);

  if (!graph || !base) {
    return <div className="h-[660px] rounded-[18px] bg-panel" />;
  }

  // Fit the layout's frame into the panel, then apply your zoom and pan. The
  // frame only changes on reset, so dragging a topic never rescales the view.
  const b = frame;
  const fit = Math.min(size.w / Math.max(1, b.x1 - b.x0), (size.h - 90) / Math.max(1, b.y1 - b.y0), 1.6);
  const scale = fit * zoom;
  const tx = size.w / 2 - ((b.x0 + b.x1) / 2) * scale + pan.x;
  const ty = size.h / 2 - ((b.y0 + b.y1) / 2) * scale + pan.y;
  const at = (id: number) => {
    const p = pos[id] ?? base[id] ?? { x: 0, y: 0 };
    return { x: p.x * scale + tx, y: p.y * scale + ty };
  };

  const changed = !samePos(pos, base);
  const neighbors = new Set<number>();
  for (const e of graph.edges) {
    if (e.source === selectedId) neighbors.add(e.target);
    if (e.target === selectedId) neighbors.add(e.source);
  }
  const needle = find.trim().toLowerCase();
  const matches = needle ? nodes.filter((n) => n.item.name.toLowerCase().includes(needle)) : [];

  const nodeColor = (n: GraphNode) => {
    if (n.id === selectedId) return "#2443C8";
    if (needle) return matches.includes(n) ? "#18242B" : "#C3CBCD";
    if (selectedId == null) return n.hub ? "#46535A" : "#18242B";
    if (neighbors.has(n.id)) return "#18242B";
    return n.hub ? "#46535A" : "#A9B4B7";
  };

  const saveLayout = async () => {
    setSaving(true);
    try {
      // Keep saved spots for topics not shown right now (other time ranges).
      const next: Saved = { ...(saved ?? {}) };
      for (const [id, p] of Object.entries(pos)) next[id] = [Math.round(p.x), Math.round(p.y)];
      await api.put("/api/ui-state/graph_layout", { value: next });
      setSaved(next);
      toast("Layout saved. The graph opens like this from now on.");
    } finally {
      setSaving(false);
    }
  };

  const forgetLayout = async () => {
    const ok = await confirm({
      title: "Go back to the automatic layout?",
      body: "Your saved arrangement is forgotten and Daybook lays the graph out on its own again. Topics and links aren't changed.",
      confirmLabel: "Use automatic layout",
    });
    if (!ok) return;
    await api.del("/api/ui-state/graph_layout");
    setSaved(null);
  };

  const btnBase = "h-[34px] cursor-pointer rounded-full border px-3 text-[13px] font-semibold disabled:cursor-default disabled:opacity-50";
  const smallBtn = `${btnBase} border-line bg-panel text-ink hover:bg-hover`;
  const primaryBtn = `${btnBase} border-accent bg-accent text-white hover:bg-accent-dark`;

  return (
    <section
      aria-label="Topic graph"
      ref={box}
      className="relative h-[660px] cursor-grab overflow-hidden rounded-[18px] bg-panel select-none active:cursor-grabbing"
      onPointerDown={(ev) => {
        if ((ev.target as Element).closest("[data-node],label,button")) return;
        panDrag.current = { x: ev.clientX, y: ev.clientY, px: pan.x, py: pan.y };
        ev.currentTarget.setPointerCapture(ev.pointerId);
      }}
      onPointerMove={(ev) => {
        const nd = nodeDrag.current;
        if (nd) {
          const dx = ev.clientX - nd.x;
          const dy = ev.clientY - nd.y;
          if (!nd.moved && Math.hypot(dx, dy) < 4) return;
          nd.moved = true;
          setPos((p) => ({ ...p, [nd.id]: { x: nd.nx + dx / scale, y: nd.ny + dy / scale } }));
          return;
        }
        const d = panDrag.current;
        if (d) setPan({ x: d.px + ev.clientX - d.x, y: d.py + ev.clientY - d.y });
      }}
      onPointerUp={() => {
        panDrag.current = null;
        const nd = nodeDrag.current;
        nodeDrag.current = null;
        if (nd && !nd.moved) onSelect(nd.id);
      }}
      onWheel={(ev) => setZoom((z) => Math.min(4, Math.max(0.4, z * (ev.deltaY < 0 ? 1.1 : 0.9))))}
    >
      <svg width={size.w} height={size.h} className="absolute inset-0" role="presentation">
        {graph.edges.map((e, i) => {
          if (!pos[e.source] || !pos[e.target]) return null;
          const a = at(e.source);
          const c = at(e.target);
          const touches = selectedId != null && (e.source === selectedId || e.target === selectedId);
          return (
            <line
              key={i}
              x1={a.x}
              y1={a.y}
              x2={c.x}
              y2={c.y}
              stroke={touches ? "#2443C8" : "#C3CBCD"}
              strokeWidth={touches ? 2 : 1.5}
              strokeDasharray={e.kind === "parent" ? undefined : "5 5"}
            />
          );
        })}
        {nodes.map((n) => {
          const p = at(n.id);
          const selected = n.id === selectedId;
          const color = nodeColor(n);
          return (
            <g
              key={n.id}
              data-node
              role="button"
              tabIndex={0}
              aria-label={`${n.item.name}, ${n.item.entry_count} ${n.item.entry_count === 1 ? "entry" : "entries"}`}
              aria-pressed={selected}
              className="cursor-pointer outline-none active:cursor-grabbing [&:focus-visible>circle]:stroke-accent [&:focus-visible>circle]:stroke-[3px]"
              onPointerDown={(ev) => {
                ev.stopPropagation();
                const cur = pos[n.id] ?? base[n.id];
                nodeDrag.current = { id: n.id, x: ev.clientX, y: ev.clientY, nx: cur.x, ny: cur.y, moved: false };
                box.current?.setPointerCapture(ev.pointerId);
              }}
              onKeyDown={(ev) => (ev.key === "Enter" || ev.key === " ") && (ev.preventDefault(), onSelect(n.id))}
            >
              <title>{`${n.item.name}: ${n.item.recent_count} recent, ${n.item.entry_count} in all. Drag to move.`}</title>
              {selected && <circle cx={p.x} cy={p.y} r={n.r + 6} fill="#DCE3F8" />}
              <circle cx={p.x} cy={p.y} r={n.r} fill={color} stroke="#FFFFFF" strokeWidth={2} />
              <text
                x={p.x}
                y={p.y + n.r + 15}
                textAnchor="middle"
                className="font-sans"
                fontSize={selected || n.hub ? 14 : 13}
                fontWeight={selected ? 700 : n.hub ? 600 : 500}
                fill={selected ? "#1A3299" : color === "#A9B4B7" || color === "#C3CBCD" ? "#56636B" : "#18242B"}
                stroke="#FFFFFF"
                strokeWidth={4}
                strokeLinejoin="round"
                paintOrder="stroke"
              >
                {n.item.name}
              </text>
            </g>
          );
        })}
      </svg>

      <label className="absolute top-3.5 left-4 flex h-[38px] w-60 items-center gap-2 rounded-full bg-ground px-3 text-sm">
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#56636B" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
          <circle cx="11" cy="11" r="7" />
          <path d="M20 20l-4-4" />
        </svg>
        <span className="sr-only">Find a topic</span>
        <input
          type="search"
          value={find}
          onChange={(ev) => setFind(ev.target.value)}
          onKeyDown={(ev) => {
            if (ev.key === "Enter" && matches[0]) onSelect(matches[0].id);
          }}
          placeholder="Find a topic"
          className="min-w-0 flex-1 border-0 bg-transparent text-ink outline-none"
        />
      </label>

      <div className="absolute top-3.5 right-4 flex flex-wrap justify-end gap-2">
        {changed && (
          <button type="button" className={primaryBtn} onClick={saveLayout} disabled={saving}>
            Save layout
          </button>
        )}
        <button
          type="button"
          className={smallBtn}
          onClick={resetView}
          disabled={!changed && zoom === 1 && pan.x === 0 && pan.y === 0}
          title={saved ? "Back to your saved layout" : "Back to the automatic layout"}
        >
          Reset view
        </button>
        {saved && (
          <button type="button" className={smallBtn} onClick={forgetLayout} title="Forget your saved layout">
            Use automatic layout
          </button>
        )}
      </div>

      <div className="absolute right-16 bottom-3.5 left-4 flex flex-wrap gap-x-4 gap-y-1.5 text-xs text-muted">
        <span className="flex items-center gap-1.5">
          <span className="h-0.5 w-[18px] bg-muted" />
          Belongs to
        </span>
        <span className="flex items-center gap-1.5">
          <span className="w-[18px] border-t-2 border-dashed border-muted" />
          Mentioned together
        </span>
        <span>Bigger dots come up more often. Drag a topic to move it.</span>
      </div>
      <div className="absolute right-3.5 bottom-3.5 flex flex-col gap-1.5">
        {[
          { label: "Zoom in", text: "+", f: 1.25 },
          { label: "Zoom out", text: "−", f: 0.8 },
        ].map((z) => (
          <button
            key={z.label}
            type="button"
            aria-label={z.label}
            onClick={() => setZoom((v) => Math.min(4, Math.max(0.4, v * z.f)))}
            className="h-9 w-9 cursor-pointer rounded-[10px] border border-line bg-panel text-lg text-ink hover:bg-hover"
          >
            {z.text}
          </button>
        ))}
      </div>
    </section>
  );
}

// ---- tree -----------------------------------------------------------------------

function TreeView({ graph, selectedId, onSelect }: { graph: TopicGraph | null; selectedId: number | null; onSelect: (id: number) => void }) {
  if (!graph) return <div className="h-[400px] rounded-[18px] bg-panel" />;
  const ids = new Set(graph.nodes.map((n) => n.id));
  const children = new Map<number | null, TopicListItem[]>();
  for (const n of graph.nodes) {
    const parent = n.parent_id != null && ids.has(n.parent_id) ? n.parent_id : null;
    if (parent == null && n.kind === "person") continue;
    children.set(parent, [...(children.get(parent) ?? []), n]);
  }
  const people = graph.nodes.filter((n) => n.kind === "person" && (n.parent_id == null || !ids.has(n.parent_id)));
  const byCount = (a: TopicListItem, b: TopicListItem) => b.recent_count - a.recent_count || a.name.localeCompare(b.name);

  const Row = ({ t, depth }: { t: TopicListItem; depth: number }) => (
    <>
      <li>
        <button
          type="button"
          onClick={() => onSelect(t.id)}
          aria-current={t.id === selectedId ? "true" : undefined}
          className={`flex w-full cursor-pointer items-baseline gap-3 rounded-lg border-0 py-2 pr-3 text-left text-[15px] text-ink ${
            t.id === selectedId ? "bg-accent-soft font-semibold text-accent-dark" : "bg-transparent hover:bg-hover"
          }`}
          style={{ paddingLeft: 12 + depth * 22 }}
        >
          <span className={depth === 0 ? "font-semibold" : ""}>{t.name}</span>
          {KIND_LABEL[t.kind] && t.kind !== "person" && <span className="text-xs text-muted">{KIND_LABEL[t.kind]}</span>}
          <span className="ml-auto flex-none text-[13px] font-normal text-muted">
            {t.entry_count} {t.entry_count === 1 ? "entry" : "entries"}
            {t.last_mentioned ? `, last ${relativeDay(t.last_mentioned).replace(/, \d.*$/, "")}` : ""}
          </span>
        </button>
      </li>
      {(children.get(t.id) ?? []).sort(byCount).map((c) => (
        <Row key={c.id} t={c} depth={depth + 1} />
      ))}
    </>
  );

  return (
    <Panel className="px-3 py-4" label="Topic tree">
      <ul className="m-0 list-none p-0">
        {(children.get(null) ?? []).sort(byCount).map((t) => (
          <Row key={t.id} t={t} depth={0} />
        ))}
      </ul>
      {people.length > 0 && (
        <>
          <h2 className="mx-3 mt-5 mb-1.5 text-[13px] font-semibold text-muted">People</h2>
          <ul className="m-0 list-none p-0">
            {people.sort(byCount).map((t) => (
              <Row key={t.id} t={t} depth={0} />
            ))}
          </ul>
        </>
      )}
    </Panel>
  );
}

// ---- the selected topic ----------------------------------------------------------

function TopicPanel({ id, onChanged, onSelect }: { id: number; onChanged: () => void; onSelect: (id: number) => void }) {
  const [t, setT] = useState<TopicDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [summarizing, setSummarizing] = useState(false);
  const [summaryError, setSummaryError] = useState<string | null>(null);
  const [showAll, setShowAll] = useState(false);
  const [mode, setMode] = useState<"view" | "rename" | "move">("view");
  const [allTopics, setAllTopics] = useState<TopicListItem[]>([]);
  const { toast } = useDialogs();
  const triedSummary = useRef(false);

  useEffect(() => {
    api
      .get<TopicDetail>(`/api/topics/${id}`)
      .then(setT)
      .catch((e) => setError(e.message));
  }, [id]);

  const summarize = async () => {
    setSummarizing(true);
    setSummaryError(null);
    try {
      setT(await api.post<TopicDetail>(`/api/topics/${id}/summary`));
    } catch (e) {
      setSummaryError(e instanceof Error ? e.message : String(e));
    } finally {
      setSummarizing(false);
    }
  };

  // The running summary is refreshed when you open a topic that has new mentions.
  useEffect(() => {
    if (t?.summary_stale && !triedSummary.current) {
      triedSummary.current = true;
      summarize();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [t?.summary_stale]);

  if (error) return <Panel className="px-7 py-6 text-danger">{error}</Panel>;
  if (!t) return <div className="h-[300px] rounded-[18px] bg-panel" />;

  const save = async (patch: Record<string, unknown>, message: string) => {
    try {
      setT(await api.patch<TopicDetail>(`/api/topics/${id}`, patch));
      setMode("view");
      onChanged();
      toast(message);
    } catch (e) {
      toast(e instanceof ApiError ? e.message : "Couldn't save that change.");
    }
  };

  const mentions = showAll ? t.mentions : t.mentions.slice(0, 3);

  return (
    <section aria-labelledby="topic-h" className="flex flex-col gap-[18px] rounded-[18px] bg-panel px-7 py-[26px]">
      <div>
        {t.breadcrumb.length > 0 && (
          <div className="text-[13px] text-muted">
            {t.breadcrumb.map((a) => (
              <span key={a.id}>
                <button type="button" onClick={() => onSelect(a.id)} className="cursor-pointer border-0 bg-transparent p-0 text-accent hover:underline">
                  {a.name}
                </button>
                <span aria-hidden="true" className="mx-1.5">
                  /
                </span>
              </span>
            ))}
            {t.name}
          </div>
        )}
        {mode === "rename" ? (
          <RenameForm name={t.name} onCancel={() => setMode("view")} onSave={(name) => save({ name }, `Renamed to “${name}”. The old name still files here.`)} />
        ) : (
          <h2 id="topic-h" className="mt-1.5 mb-0 font-serif text-[28px] leading-[1.2] font-medium">
            {t.name}
          </h2>
        )}
        <p className="mt-1.5 mb-0 text-sm text-muted">
          {KIND_LABEL[t.kind] ? `${KIND_LABEL[t.kind]}. ` : ""}
          {t.entry_count} {t.entry_count === 1 ? "entry" : "entries"}
          {t.first_mentioned && t.entry_count > 1 ? ` since ${longDate(t.first_mentioned).replace(/^\w+, /, "")}` : ""}.
          {t.last_mentioned ? ` Last mentioned ${relativeDay(t.last_mentioned).replace(/^(\d.*) today$/, "today at $1")}.` : ""}
        </p>
      </div>

      {summarizing ? (
        <p className="m-0 flex items-center gap-2.5 text-sm text-muted">
          <Spinner /> Updating the summary from {t.entry_count} mentions…
        </p>
      ) : t.summary ? (
        <p className="m-0 font-serif text-[15px] leading-[1.65] text-[#2E3A40]">{t.summary}</p>
      ) : t.description ? (
        <p className="m-0 font-serif text-[15px] leading-[1.65] text-[#2E3A40]">{t.description}</p>
      ) : null}
      {summaryError && (
        <p className="m-0 text-sm text-danger">
          Couldn't update the summary: {summaryError}{" "}
          <button type="button" onClick={summarize} className="cursor-pointer border-0 bg-transparent p-0 font-semibold text-accent hover:underline">
            Try again
          </button>
        </p>
      )}

      {(t.children.length > 0 || t.related.length > 0 || t.aliases.length > 0) && (
        <div className="flex flex-col gap-2 text-sm">
          {t.children.length > 0 && (
            <Fact label="Sub-topics">
              {t.children.map((c, i) => (
                <span key={c.id}>
                  {i > 0 && ", "}
                  <TopicLink id={c.id} name={c.name} onSelect={onSelect} /> ({c.entry_count})
                </span>
              ))}
            </Fact>
          )}
          {t.related.length > 0 && (
            <Fact label="Comes up with">
              {t.related.map((r, i) => (
                <span key={r.id}>
                  {i > 0 && ", "}
                  <TopicLink id={r.id} name={r.name} onSelect={onSelect} />
                </span>
              ))}
            </Fact>
          )}
          {t.aliases.length > 0 && <Fact label="Also heard as">{t.aliases.join(", ")}</Fact>}
        </div>
      )}

      <div className="flex flex-col border-t border-line-soft">
        <h3 className="mt-4 mb-1.5 text-[15px] font-semibold">Mentions</h3>
        {mentions.map((m, i) => (
          <a
            key={m.entry_id}
            href={entryHref(m.entry_id)}
            className={`block py-2.5 text-ink no-underline hover:text-ink ${i < mentions.length - 1 ? "border-b border-line-soft" : ""}`}
          >
            <span className="flex items-center justify-between gap-2 text-[13px] text-muted">
              <span>{relativeDay(m.recorded_at)}</span>
              <MoodChip valence={m.mood_valence} label={m.mood_label} />
            </span>
            <span className="mt-0.5 block font-serif text-[15px] leading-[1.55]">
              {m.excerpt ? `“${m.excerpt}”` : (m.title ?? "Untitled entry")}
            </span>
            {(m.via || (m.excerpt && m.title)) && (
              <span className="mt-0.5 block text-[13px] text-muted">
                {m.excerpt && m.title ? `From “${m.title}”` : ""}
                {m.via ? `${m.excerpt && m.title ? ", under " : "Under "}${m.via}` : ""}
              </span>
            )}
          </a>
        ))}
        {t.mentions.length > 3 && (
          <button
            type="button"
            onClick={() => setShowAll((v) => !v)}
            className="mt-2.5 cursor-pointer self-start border-0 bg-transparent p-0 text-sm font-semibold text-accent hover:underline"
          >
            {showAll ? "Show fewer" : `See all ${t.entry_count} entries`}
          </button>
        )}
      </div>

      {mode === "move" ? (
        <MoveForm
          topic={t}
          topics={allTopics}
          onCancel={() => setMode("view")}
          onSave={(parentId, parentName) =>
            save({ parent_id: parentId }, parentName ? `Moved under ${parentName}.` : "Moved to the top level.")
          }
        />
      ) : (
        <div className="flex flex-wrap gap-2 border-t border-line-soft pt-4">
          <Button className="h-9 px-3.5" onClick={() => setMode("rename")}>
            Rename
          </Button>
          <Button
            className="h-9 px-3.5"
            onClick={async () => {
              setAllTopics(await api.get<TopicListItem[]>("/api/topics"));
              setMode("move");
            }}
          >
            Move under…
          </Button>
          <Button className="h-9 px-3.5" variant="ghost" onClick={() => go(href("search", { topic: t.id, q: t.name }).slice(2))}>
            Search in this topic
          </Button>
        </div>
      )}
    </section>
  );
}

function Fact({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex gap-2.5">
      <span className="flex-[0_0_104px] text-muted">{label}</span>
      <span>{children}</span>
    </div>
  );
}

function TopicLink({ id, name, onSelect }: { id: number; name: string; onSelect: (id: number) => void }) {
  return (
    <button type="button" onClick={() => onSelect(id)} className="cursor-pointer border-0 bg-transparent p-0 text-accent hover:underline">
      {name}
    </button>
  );
}

function RenameForm({ name, onSave, onCancel }: { name: string; onSave: (name: string) => void; onCancel: () => void }) {
  const [value, setValue] = useState(name);
  return (
    <form
      className="mt-2 flex flex-wrap gap-2"
      onSubmit={(ev) => {
        ev.preventDefault();
        if (value.trim() && value.trim() !== name) onSave(value.trim());
        else onCancel();
      }}
    >
      <label className="sr-only" htmlFor="rename">
        New name
      </label>
      <input
        id="rename"
        autoFocus
        value={value}
        onChange={(ev) => setValue(ev.target.value)}
        className="h-10 min-w-0 flex-1 rounded-lg border border-[#B9C3C5] px-3 font-serif text-xl text-ink"
      />
      <Button type="submit" variant="primary">
        Save
      </Button>
      <Button onClick={onCancel}>Cancel</Button>
    </form>
  );
}

function MoveForm({
  topic,
  topics,
  onSave,
  onCancel,
}: {
  topic: TopicDetail;
  topics: TopicListItem[];
  onSave: (parentId: number | null, parentName: string | null) => void;
  onCancel: () => void;
}) {
  // A topic can't go under itself or anything beneath it.
  const blocked = new Set<number>([topic.id]);
  let grew = true;
  while (grew) {
    grew = false;
    for (const t of topics) {
      if (t.parent_id != null && blocked.has(t.parent_id) && !blocked.has(t.id)) {
        blocked.add(t.id);
        grew = true;
      }
    }
  }
  const options = topics.filter((t) => !blocked.has(t.id) && t.kind !== "person");
  const [value, setValue] = useState(topic.parent_id != null ? String(topic.parent_id) : "");
  return (
    <form
      className="flex flex-col gap-2.5 border-t border-line-soft pt-4"
      onSubmit={(ev) => {
        ev.preventDefault();
        const id = value ? Number(value) : null;
        onSave(id, id != null ? (topics.find((t) => t.id === id)?.name ?? null) : null);
      }}
    >
      <label htmlFor="move" className="text-sm font-semibold">
        Move “{topic.name}” under
      </label>
      <select id="move" value={value} onChange={(ev) => setValue(ev.target.value)} className="h-10 rounded-lg border border-[#B9C3C5] bg-panel px-2.5 text-[15px] text-ink">
        <option value="">Nothing (top level)</option>
        {options.map((t) => (
          <option key={t.id} value={t.id}>
            {t.parent ? `${t.parent} / ${t.name}` : t.name}
          </option>
        ))}
      </select>
      <div className="flex gap-2">
        <Button type="submit" variant="primary">
          Move
        </Button>
        <Button onClick={onCancel}>Cancel</Button>
      </div>
    </form>
  );
}
