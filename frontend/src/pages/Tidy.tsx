import { useEffect, useState } from "react";
import { api, ApiError } from "../api";
import { useDialogs } from "../components/Confirm";
import { Button, Panel, Spinner } from "../components/ui";
import { longDate } from "../format";

interface Proposal {
  action: "merge" | "rename" | "move" | "group" | "archive";
  text: string;
  reason: string;
  sure: boolean;
  entries: number;
}

interface HistoryItem {
  id: number;
  kind: string;
  summary: string;
  created_at: string;
  undone_at: string | null;
}

interface TidyState {
  reviewed_at: string | null;
  topic_count: number | null;
  proposals: Proposal[];
  history: HistoryItem[];
  results?: ({ id: number; summary: string } | { error: string })[];
}

const ACTION = { merge: "Merge", rename: "Rename", move: "Move", group: "Group", archive: "Archive" };

export default function TidyPage({ local }: { local: boolean }) {
  const [data, setData] = useState<TidyState | null>(null);
  const [ticked, setTicked] = useState<Set<number>>(new Set());
  const [busy, setBusy] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const { toast } = useDialogs();

  const show = (d: TidyState) => {
    setData(d);
    setTicked(new Set(d.proposals.flatMap((p, i) => (p.sure ? [i] : []))));
  };
  useEffect(() => {
    api.get<TidyState>("/api/tidy").then(show);
  }, []);

  const call = async (label: string, f: () => Promise<TidyState>) => {
    setBusy(label);
    setProblem(null);
    try {
      const d = await f();
      show(d);
      return d;
    } catch (e) {
      setProblem(e instanceof ApiError ? e.message : "Something went wrong. Try again.");
    } finally {
      setBusy(null);
    }
  };

  const apply = async () => {
    const d = await call("Applying", () => api.post<TidyState>("/api/tidy/apply", { indexes: [...ticked] }));
    const failed = d?.results?.filter((r) => "error" in r) ?? [];
    const ok = (d?.results?.length ?? 0) - failed.length;
    if (ok) toast(`${ok} ${ok === 1 ? "change" : "changes"} applied. You can undo them below.`);
    if (failed.length) setProblem(failed.map((f) => ("error" in f ? f.error : "")).join(" "));
  };

  const undo = async (item: HistoryItem) => {
    setProblem(null);
    try {
      const r = await api.post<{ history: HistoryItem[] }>(`/api/operations/${item.id}/undo`);
      setData((d) => (d ? { ...d, history: r.history } : d));
      toast(`Undone: ${item.summary}.`);
    } catch (e) {
      setProblem(e instanceof ApiError ? e.message : "Couldn't undo that.");
    }
  };

  const proposals = data?.proposals ?? [];
  const history = (data?.history ?? []).filter((h) => !h.undone_at);

  return (
    <>
      <header className="flex flex-wrap items-end justify-between gap-x-8 gap-y-4">
        <div className="flex-[1_1_520px]">
          <nav aria-label="Breadcrumb" className="mb-2 text-sm text-muted">
            <a href="#/topics" className="font-semibold">
              Topics
            </a>
          </nav>
          <h1 className="m-0 font-serif text-[40px] leading-[1.15] font-medium tracking-[-0.015em]">Tidy up topics</h1>
          <p className="mt-2 mb-0 max-w-[68ch] text-[15px] leading-[1.55] text-[#46535A]">
            {data?.reviewed_at
              ? `Daybook reviewed ${data.topic_count} topics and suggests ${proposals.length} ${proposals.length === 1 ? "change" : "changes"}. `
              : "Daybook can review your topics and suggest merges, clearer names and groupings. "}
            Nothing is deleted: merged topics become alternate names, archived topics are only hidden, and every change can be undone.
          </p>
        </div>
        <div className="flex flex-wrap gap-2.5">
          <Button onClick={() => call("Reviewing", () => api.post<TidyState>("/api/tidy/review"))} disabled={!!busy}>
            {data?.reviewed_at ? "Review again" : "Review my topics"}
          </Button>
          {proposals.length > 0 && (
            <Button variant="primary" onClick={apply} disabled={!!busy || ticked.size === 0}>
              Apply {ticked.size} {ticked.size === 1 ? "change" : "changes"}
            </Button>
          )}
        </div>
      </header>

      {busy && (
        <Panel className="flex items-center gap-3 px-6 py-4 text-[15px]">
          <Spinner />
          {busy === "Reviewing" ? `${local ? "The model on this computer" : "Claude"} is reviewing your topics. ${local ? "This can take a few minutes" : "This takes up to a minute"}.` : "Applying your changes."}
        </Panel>
      )}
      {problem && <p className="m-0 rounded-xl bg-danger-soft px-4 py-3 text-sm text-danger">{problem}</p>}

      {data?.reviewed_at && proposals.length === 0 && !busy && (
        <Panel className="px-6 py-5 text-[15px]">Nothing to suggest right now. Your topics look tidy.</Panel>
      )}

      {proposals.length > 0 && (
        <div className="overflow-x-auto rounded-[18px] bg-panel">
          <table className="w-full min-w-[760px] border-separate border-spacing-0 text-[15px] leading-normal">
            <thead>
              <tr className="bg-hover text-left text-[13px] text-[#46535A]">
                <th scope="col" className="w-[7%] px-4 py-3.5 font-semibold">
                  Apply
                </th>
                <th scope="col" className="w-[14%] px-4 py-3.5 font-semibold">
                  Change
                </th>
                <th scope="col" className="px-4 py-3.5 font-semibold">
                  What happens
                </th>
                <th scope="col" className="w-[16%] px-4 py-3.5 text-right font-semibold">
                  Entries affected
                </th>
              </tr>
            </thead>
            <tbody>
              {proposals.map((p, i) => {
                const cell = `px-4 py-3.5 align-top ${i < proposals.length - 1 ? "border-b border-line-soft" : ""}`;
                return (
                  <tr key={`${p.action}-${p.text}`}>
                    <td className={cell}>
                      <input
                        type="checkbox"
                        checked={ticked.has(i)}
                        onChange={(e) =>
                          setTicked((t) => {
                            const n = new Set(t);
                            if (e.target.checked) n.add(i);
                            else n.delete(i);
                            return n;
                          })
                        }
                        aria-label={`Apply: ${ACTION[p.action].toLowerCase()} ${p.text}`}
                        className="mt-0.5 h-[18px] w-[18px] cursor-pointer accent-accent"
                      />
                    </td>
                    <th scope="row" className={`${cell} text-left font-semibold`}>
                      {ACTION[p.action]}
                    </th>
                    <td className={cell}>
                      <div>
                        {p.text}
                        {!p.sure && (
                          <span className="ml-1.5 rounded-full bg-[#FBEEDF] px-2 py-0.5 text-xs font-semibold text-[#7A3D0B]">Not sure</span>
                        )}
                      </div>
                      <div className="text-[13px] text-muted">{p.reason}</div>
                    </td>
                    <td className={`${cell} text-right tabular-nums`}>{p.entries}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      {history.length > 0 && (
        <section aria-labelledby="hist-h" className="rounded-[18px] bg-panel px-[26px] py-[22px]">
          <h2 id="hist-h" className="mt-0 mb-1.5 text-[17px] font-semibold">
            Recent changes
          </h2>
          {history.map((h, i) => (
            <div
              key={h.id}
              className={`flex flex-wrap items-center justify-between gap-x-4 gap-y-2 py-3 text-[15px] ${i < history.length - 1 ? "border-b border-line-soft" : ""}`}
            >
              <span>
                <span className="text-muted">{longDate(h.created_at).replace(/^\w+, /, "")}:</span> {h.summary}
              </span>
              <Button onClick={() => undo(h)}>Undo</Button>
            </div>
          ))}
        </section>
      )}
    </>
  );
}
