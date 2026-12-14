import { useEffect, useState } from "react";
import { api } from "../api";
import { useDialogs } from "../components/Confirm";
import { Button, Panel } from "../components/ui";
import { longDate, relativeDay } from "../format";

interface TrashContents {
  entries: { id: string; title: string | null; recorded_at: string; deleted_at: string; source: string }[];
  chats: { id: number; title: string; created_at: string; deleted_at: string }[];
  todos: { id: number; text: string; deleted_at: string }[];
  rollups: { id: number; kind: string; title: string; created_at: string; deleted_at: string }[];
}

type Kind = "entry" | "chat" | "todo" | "rollup";
interface Row {
  kind: Kind;
  id: string | number;
  label: string;
  detail: string;
  deleted_at: string;
}

const NOUN: Record<Kind, [string, string]> = {
  entry: ["entry", "entries"],
  chat: ["chat", "chats"],
  todo: ["to-do", "to-dos"],
  rollup: ["rollup", "rollups"],
};

function rowsOf(t: TrashContents): Row[] {
  return [
    ...t.entries.map((e) => ({
      kind: "entry" as const,
      id: e.id,
      label: e.title ?? (e.source === "upload" ? "Voice memo" : "Recording"),
      detail: `Entry from ${longDate(e.recorded_at)}`,
      deleted_at: e.deleted_at,
    })),
    ...t.chats.map((c) => ({ kind: "chat" as const, id: c.id, label: c.title, detail: "Chat", deleted_at: c.deleted_at })),
    ...t.todos.map((x) => ({ kind: "todo" as const, id: x.id, label: x.text, detail: "To-do", deleted_at: x.deleted_at })),
    ...t.rollups.map((r) => ({
      kind: "rollup" as const,
      id: r.id,
      label: r.title,
      detail: `Earlier version of a ${r.kind === "custom" ? "" : `${r.kind} `}rollup`,
      deleted_at: r.deleted_at,
    })),
  ].sort((a, b) => b.deleted_at.localeCompare(a.deleted_at));
}

function countText(rows: Row[]): string {
  const counts = new Map<Kind, number>();
  for (const r of rows) counts.set(r.kind, (counts.get(r.kind) ?? 0) + 1);
  const parts = [...counts].map(([k, n]) => `${n} ${NOUN[k][n === 1 ? 0 : 1]}`);
  return parts.length <= 1 ? parts.join("") : `${parts.slice(0, -1).join(", ")} and ${parts[parts.length - 1]}`;
}

export default function TrashPage() {
  const [data, setData] = useState<TrashContents | null>(null);
  const { confirm, toast } = useDialogs();
  useEffect(() => {
    api.get<TrashContents>("/api/trash").then(setData);
  }, []);

  const rows = data ? rowsOf(data) : [];

  const restore = async (r: Row) => {
    setData(await api.post<TrashContents>("/api/trash/restore", { kind: r.kind, id: r.id }));
    toast(`Restored “${r.label}”.`);
  };

  const deleteOne = async (r: Row) => {
    const ok = await confirm({
      title: `Delete this ${NOUN[r.kind][0]} for good?`,
      body: (
        <>
          “{r.label}” will be deleted permanently
          {r.kind === "entry" ? ", with its transcript, audio, to-dos and follow-up answers" : ""}. This can't be undone.
        </>
      ),
      confirmLabel: "Delete for good",
      danger: true,
    });
    if (!ok) return;
    setData(await api.post<TrashContents>("/api/trash/delete", { items: [{ kind: r.kind, id: r.id }], confirm: true }));
  };

  const empty = async () => {
    const ok = await confirm({
      title: "Empty Trash?",
      body: (
        <>
          This permanently deletes {countText(rows)}
          {data && data.entries.length ? ", including their transcripts, audio, to-dos and follow-up answers" : ""}. This can't be undone.
        </>
      ),
      confirmLabel: "Empty Trash",
      danger: true,
    });
    if (!ok) return;
    setData(await api.post<TrashContents>("/api/trash/empty", { confirm: true }));
    toast("Trash is empty.");
  };

  return (
    <>
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="m-0 font-serif text-[40px] leading-[1.15] font-medium tracking-[-0.015em]">Trash</h1>
          <p className="mt-1.5 mb-0 max-w-[64ch] text-[15px] text-muted">
            Things you delete wait here until you empty Trash. Nothing in here is deleted on its own.
          </p>
        </div>
        {rows.length > 0 && (
          <Button variant="danger" onClick={empty}>
            Empty Trash…
          </Button>
        )}
      </header>

      {data && rows.length === 0 ? (
        <Panel className="px-6 py-5 text-[15px] text-muted">Trash is empty.</Panel>
      ) : (
        rows.length > 0 && (
          <Panel className="px-6 py-2">
            {rows.map((r, i) => (
              <div
                key={`${r.kind}-${r.id}`}
                className={`flex flex-wrap items-center justify-between gap-x-4 gap-y-2 py-3.5 ${i < rows.length - 1 ? "border-b border-line-soft" : ""}`}
              >
                <div className="min-w-0 flex-[1_1_360px]">
                  <div className="text-[15px] font-semibold">{r.label}</div>
                  <div className="text-[13px] text-muted">
                    {r.detail}. Moved to Trash {relativeDay(r.deleted_at)}.
                  </div>
                </div>
                <span className="flex gap-2">
                  <Button onClick={() => restore(r)}>Restore</Button>
                  <Button variant="ghost" onClick={() => deleteOne(r)} className="text-danger hover:bg-danger-soft">
                    Delete for good
                  </Button>
                </span>
              </div>
            ))}
          </Panel>
        )
      )}
    </>
  );
}
