import { useEffect, useRef, useState } from "react";
import { api, ApiError, type Todo, type TopicListItem } from "../api";
import { relativeDay } from "../format";
import { entryHref } from "../router";
import { useDialogs } from "./Confirm";
import { Button } from "./ui";

export function dueLabel(due: string | null, today = new Date()): { text: string; overdue: boolean; soon: boolean } | null {
  if (!due) return null;
  const d = new Date(`${due}T12:00:00`);
  const t = new Date(today.getFullYear(), today.getMonth(), today.getDate(), 12);
  const days = Math.round((d.getTime() - t.getTime()) / 86_400_000);
  if (days === 0) return { text: "Today", overdue: false, soon: true };
  if (days === 1) return { text: "Tomorrow", overdue: false, soon: true };
  if (days === -1) return { text: "Yesterday", overdue: true, soon: true };
  const sameYear = d.getFullYear() === t.getFullYear();
  const text = d.toLocaleDateString([], { weekday: "short", month: "short", day: "numeric", ...(sameYear ? {} : { year: "numeric" }) });
  return { text, overdue: days < 0, soon: days >= 0 && days <= 7 };
}

/**
 * One to-do: the checkbox ticks it off; the text opens the editor.
 */
export function TodoCheck({
  todo,
  onChange,
  showSource = true,
  showTopic = false,
}: {
  todo: Todo;
  onChange: () => void;
  showSource?: boolean;
  showTopic?: boolean;
}) {
  const { toast } = useDialogs();
  const [done, setDone] = useState(!!todo.done_at);
  const [editing, setEditing] = useState(false);
  useEffect(() => setDone(!!todo.done_at), [todo.done_at]);

  const toggle = async () => {
    const next = !done;
    setDone(next);
    await api.patch(`/api/todos/${todo.id}`, { done: next });
    if (next) {
      toast("To-do ticked off.", {
        label: "Undo",
        run: async () => {
          await api.patch(`/api/todos/${todo.id}`, { done: false });
          setDone(false);
          onChange();
        },
      });
    }
    onChange();
  };

  const due = dueLabel(todo.due_date);
  const meta = [
    due && !done ? { key: "due", node: <span className={due.overdue ? "font-semibold text-warn-ink" : ""}>
            Due {/^(Today|Tomorrow|Yesterday)$/.test(due.text) ? due.text.toLowerCase() : due.text}
          </span> } : null,
    showTopic && todo.topic ? { key: "topic", node: <span>{todo.topic}</span> } : null,
    showSource && todo.entry_id && todo.recorded_at
      ? { key: "src", node: <a href={entryHref(todo.entry_id)}>From {relativeDay(todo.recorded_at)}</a> }
      : showSource && !todo.entry_id
        ? { key: "src", node: <span>Added by you</span> }
        : null,
  ].filter(Boolean) as { key: string; node: React.ReactNode }[];

  return (
    <div className="flex items-start gap-3 text-[15px] leading-[1.4]">
      <input
        type="checkbox"
        checked={done}
        onChange={toggle}
        aria-label={`${done ? "Not done" : "Mark done"}: ${todo.text}`}
        className="mt-px h-[18px] w-[18px] flex-none cursor-pointer accent-accent"
      />
      <div className="min-w-0 flex-1">
        <button
          type="button"
          onClick={() => setEditing(true)}
          className={`block cursor-pointer rounded border-0 bg-transparent p-0 text-left text-[15px] leading-[1.4] hover:text-accent ${
            done ? "text-muted line-through" : "text-ink"
          }`}
          title="Edit this to-do"
        >
          {todo.text}
        </button>
        {todo.notes && !done && <p className="mt-0.5 mb-0 line-clamp-2 text-[13px] text-body">{todo.notes}</p>}
        {meta.length > 0 && (
          <div className="mt-0.5 text-[13px] text-muted">
            {meta.map((m, i) => (
              <span key={m.key}>
                {i > 0 && <span aria-hidden="true">, </span>}
                {m.node}
              </span>
            ))}
          </div>
        )}
        {todo.suggested_done_entry && !done && <DoneSuggestion todo={todo} onChange={onChange} />}
      </div>
      {editing && <TodoEditor todo={todo} onClose={() => setEditing(false)} onSaved={onChange} />}
    </div>
  );
}

export function DoneSuggestion({ todo, onChange }: { todo: Todo; onChange: () => void }) {
  const answer = async (accept: boolean) => {
    await api.post(`/api/todos/${todo.id}/suggestion`, { accept });
    onChange();
  };
  return (
    <div className="mt-2 rounded-xl bg-accent-soft px-3.5 py-2.5 text-[13px] leading-normal text-accent-dark">
      <span className="font-semibold">Sounds done?</span>{" "}
      {todo.suggested_done_at && todo.suggested_done_entry ? (
        <a href={entryHref(todo.suggested_done_entry)}>{relativeDay(todo.suggested_done_at)}</a>
      ) : (
        "A later entry"
      )}{" "}
      you said “{todo.suggested_done_quote}”
      <span className="mt-1.5 flex gap-2">
        <button
          type="button"
          onClick={() => answer(true)}
          className="h-7 cursor-pointer rounded-full border-0 bg-accent px-3 text-[13px] font-semibold text-white hover:bg-accent-dark"
        >
          Yes, tick it off
        </button>
        <button
          type="button"
          onClick={() => answer(false)}
          className="h-7 cursor-pointer rounded-full border border-[#B9C3C5] bg-panel px-3 text-[13px] font-semibold text-ink hover:bg-hover"
        >
          Not yet
        </button>
      </span>
    </div>
  );
}

const field = "w-full rounded-lg border border-[#B9C3C5] bg-panel px-3 text-[15px] text-ink";

/** Edit (or, with todo = null, add) a to-do. */
export function TodoEditor({
  todo,
  onClose,
  onSaved,
}: {
  todo: Todo | null;
  onClose: () => void;
  onSaved: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const { toast } = useDialogs();
  const [text, setText] = useState(todo?.text ?? "");
  const [notes, setNotes] = useState(todo?.notes ?? "");
  const [due, setDue] = useState(todo?.due_date ?? "");
  const [topicId, setTopicId] = useState<string>(todo?.topic_id != null ? String(todo.topic_id) : "");
  const [topics, setTopics] = useState<TopicListItem[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    ref.current?.showModal();
    api.get<TopicListItem[]>("/api/topics").then(setTopics).catch(() => undefined);
  }, []);

  const save = async () => {
    setSaving(true);
    setError(null);
    const body = { text, notes, due_date: due || null, topic_id: topicId ? Number(topicId) : null };
    try {
      if (todo) await api.patch(`/api/todos/${todo.id}`, body);
      else await api.post("/api/todos", body);
      onSaved();
      onClose();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Couldn't save the to-do.");
    } finally {
      setSaving(false);
    }
  };

  const remove = async () => {
    if (!todo) return;
    await api.del(`/api/todos/${todo.id}`);
    onSaved();
    onClose();
    toast("To-do deleted.", {
      label: "Undo",
      run: async () => {
        await api.post(`/api/todos/${todo.id}/restore`);
        onSaved();
      },
    });
  };

  return (
    <dialog
      ref={ref}
      onCancel={(e) => {
        e.preventDefault();
        onClose();
      }}
      onClick={(e) => e.target === ref.current && onClose()}
      className="m-auto w-[520px] max-w-[calc(100vw-32px)] rounded-[18px] border-0 bg-panel p-0 text-ink shadow-[0_20px_60px_rgba(24,36,43,0.25)] backdrop:bg-[rgba(24,36,43,0.35)]"
    >
      <form
        className="flex flex-col gap-4 p-6"
        onSubmit={(e) => {
          e.preventDefault();
          save();
        }}
      >
        <h2 className="m-0 text-lg font-semibold">{todo ? "Edit to-do" : "Add a to-do"}</h2>
        <label className="flex flex-col gap-1.5 text-sm font-semibold">
          To-do
          <input autoFocus value={text} onChange={(e) => setText(e.target.value)} className={`${field} h-10 font-normal`} />
        </label>
        <label className="flex flex-col gap-1.5 text-sm font-semibold">
          Notes
          <textarea
            rows={4}
            value={notes}
            onChange={(e) => setNotes(e.target.value)}
            placeholder="Context, links, who to call…"
            className={`${field} resize-y py-2 font-normal leading-normal`}
          />
        </label>
        <div className="flex flex-wrap gap-4">
          <label className="flex flex-[1_1_180px] flex-col gap-1.5 text-sm font-semibold">
            Due
            <span className="flex gap-2">
              <input type="date" value={due} onChange={(e) => setDue(e.target.value)} className={`${field} h-10 font-normal`} />
              {due && (
                <button type="button" onClick={() => setDue("")} className="cursor-pointer border-0 bg-transparent text-sm font-semibold text-accent">
                  Clear
                </button>
              )}
            </span>
          </label>
          <label className="flex flex-[1_1_200px] flex-col gap-1.5 text-sm font-semibold">
            Topic
            <select value={topicId} onChange={(e) => setTopicId(e.target.value)} className={`${field} h-10 font-normal`}>
              <option value="">None</option>
              {topics
                .map((t) => ({ id: t.id, label: t.parent ? `${t.parent} / ${t.name}` : t.name }))
                .sort((a, b) => a.label.localeCompare(b.label))
                .map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.label}
                  </option>
                ))}
            </select>
          </label>
        </div>
        {todo?.entry_id && todo.recorded_at && (
          <p className="m-0 text-[13px] text-muted">
            From <a href={entryHref(todo.entry_id)}>{todo.entry_title ?? "an entry"}</a>, {relativeDay(todo.recorded_at)}.
          </p>
        )}
        {error && <p className="m-0 text-sm text-danger">{error}</p>}
        <div className="mt-1 flex flex-wrap items-center gap-2.5">
          {todo && (
            <Button variant="ghost" onClick={remove} className="-ml-2 text-danger hover:bg-danger-soft">
              Delete
            </Button>
          )}
          <span className="flex-1" />
          <Button onClick={onClose}>Cancel</Button>
          <Button type="submit" variant="primary" disabled={!text.trim() || saving}>
            {todo ? "Save" : "Add to-do"}
          </Button>
        </div>
      </form>
    </dialog>
  );
}
