import { useEffect, useState } from "react";
import { api, type Todo, type TodoOverview } from "../api";
import { useDialogs } from "../components/Confirm";
import { DoneSuggestion, dueLabel, TodoEditor } from "../components/Todo";
import { Button } from "../components/ui";
import { usePolled } from "../hooks";
import { entryHref } from "../router";
import { Toggle } from "./Search";

type Group = { key: string; title: string; todos: Todo[] };

export default function TodosPage() {
  const { data, refresh } = usePolled(() => api.get<TodoOverview>("/api/todos"), 30000);
  const [by, setBy] = useState<"due" | "topic">(() => (localStorage.getItem("daybook-todos-by") === "topic" ? "topic" : "due"));
  const [adding, setAdding] = useState(false);
  useEffect(() => localStorage.setItem("daybook-todos-by", by), [by]);

  const open = data?.open ?? [];
  const done = data?.done ?? [];
  const groups = by === "due" ? byDue(open) : byTopic(open);

  return (
    <>
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="m-0 font-serif text-[40px] leading-[1.15] font-medium tracking-[-0.015em]">To-dos</h1>
          <p className="mt-1.5 mb-0 text-[15px] text-muted">
            {!data
              ? " "
              : open.length
                ? `${open.length} open.${done.length ? ` ${done.length} done in the last week.` : ""} Click a to-do to add notes or change its date.`
                : "Nothing open. To-dos you mention in an entry show up here, or add one yourself."}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2.5">
          <Toggle
            label="Group by"
            value={by}
            options={[
              { value: "due", label: "By due date" },
              { value: "topic", label: "By topic" },
            ]}
            onChange={(v) => setBy(v as "due" | "topic")}
          />
          <Button variant="primary" onClick={() => setAdding(true)}>
            Add a to-do
          </Button>
        </div>
      </header>

      {groups.map((g) => (
        <TodoTable key={g.key} title={g.title} todos={g.todos} onChange={refresh} showTopic={by === "due"} />
      ))}
      {done.length > 0 && <TodoTable title="Done in the last 7 days" todos={done} onChange={refresh} showTopic done />}

      <p className="m-0 rounded-[14px] bg-sidebar px-5 py-4 text-sm leading-[1.55] text-[#2E3A40]">
        When you say something like “I finally sent Priya the checklist” in a later recording, Daybook asks whether to tick that to-do off. It
        never marks one done without asking.
      </p>

      {adding && <TodoEditor todo={null} onClose={() => setAdding(false)} onSaved={refresh} />}
    </>
  );
}

function shortDate(iso: string): string {
  const d = new Date(iso);
  const sameYear = d.getFullYear() === new Date().getFullYear();
  return d.toLocaleDateString([], { month: "short", day: "numeric", ...(sameYear ? {} : { year: "numeric" }) });
}

function byDue(todos: Todo[]): Group[] {
  const overdue: Todo[] = [];
  const soon: Todo[] = [];
  const later: Todo[] = [];
  const none: Todo[] = [];
  for (const t of todos) {
    const d = dueLabel(t.due_date);
    if (!d) none.push(t);
    else if (d.overdue) overdue.push(t);
    else if (d.soon) soon.push(t);
    else later.push(t);
  }
  return [
    { key: "overdue", title: "Overdue", todos: overdue },
    { key: "soon", title: "Due this week", todos: soon },
    { key: "later", title: "Later", todos: later },
    { key: "none", title: "No due date", todos: none },
  ].filter((g) => g.todos.length);
}

function byTopic(todos: Todo[]): Group[] {
  const map = new Map<string, Todo[]>();
  for (const t of todos) map.set(t.topic ?? "", [...(map.get(t.topic ?? "") ?? []), t]);
  return [...map.entries()]
    .sort(([a], [b]) => (a === "" ? 1 : b === "" ? -1 : a.localeCompare(b)))
    .map(([topic, list]) => ({ key: topic || "-", title: topic || "No topic", todos: list }));
}

function TodoTable({
  title,
  todos,
  onChange,
  showTopic,
  done = false,
}: {
  title: string;
  todos: Todo[];
  onChange: () => void;
  showTopic: boolean;
  done?: boolean;
}) {
  const id = `todos-${title.replace(/\W+/g, "-").toLowerCase()}`;
  return (
    <section aria-labelledby={id} className="flex flex-col gap-2.5">
      <h2 id={id} className="m-0 text-[17px] font-semibold">
        {title}
      </h2>
      <div className="overflow-x-auto rounded-[18px] bg-panel">
        <table className="w-full min-w-[720px] border-separate border-spacing-0 text-[15px] leading-[1.45]">
          <thead>
            <tr className="bg-hover text-left text-[13px] text-[#46535A]">
              <th scope="col" className="w-[7%] px-4 py-2.5 font-semibold">
                Done
              </th>
              <th scope="col" className="px-4 py-2.5 font-semibold">
                To-do
              </th>
              {showTopic && (
                <th scope="col" className="w-[18%] px-4 py-2.5 font-semibold">
                  Topic
                </th>
              )}
              <th scope="col" className="w-[18%] px-4 py-2.5 font-semibold">
                From
              </th>
              <th scope="col" className="w-[16%] px-4 py-2.5 font-semibold">
                {done ? "Finished" : "Due"}
              </th>
            </tr>
          </thead>
          <tbody>
            {todos.map((t, i) => (
              <TodoRow key={t.id} todo={t} onChange={onChange} showTopic={showTopic} last={i === todos.length - 1} />
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function TodoRow({ todo, onChange, showTopic, last }: { todo: Todo; onChange: () => void; showTopic: boolean; last: boolean }) {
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
          onChange();
        },
      });
    }
    onChange();
  };

  const due = dueLabel(todo.due_date);
  const cell = `px-4 py-3 align-top ${last ? "" : "border-b border-line-soft"}`;
  return (
    <tr className={done ? "text-muted" : ""}>
      <td className={cell}>
        <input
          type="checkbox"
          checked={done}
          onChange={toggle}
          aria-label={`${done ? "Not done" : "Mark done"}: ${todo.text}`}
          className="mt-0.5 h-[18px] w-[18px] cursor-pointer accent-accent"
        />
      </td>
      <th scope="row" className={`${cell} text-left font-medium`}>
        <button
          type="button"
          onClick={() => setEditing(true)}
          title="Edit this to-do"
          className={`cursor-pointer border-0 bg-transparent p-0 text-left text-[15px] leading-[1.45] font-medium hover:text-accent ${
            done ? "text-muted line-through" : "text-ink"
          }`}
        >
          {todo.text}
        </button>
        {todo.notes && <p className="mt-0.5 mb-0 line-clamp-2 text-[13px] font-normal text-body">{todo.notes}</p>}
        {todo.suggested_done_entry && !done && (
          <div className="font-normal">
            <DoneSuggestion todo={todo} onChange={onChange} />
          </div>
        )}
        {editing && <TodoEditor todo={todo} onClose={() => setEditing(false)} onSaved={onChange} />}
      </th>
      {showTopic && <td className={cell}>{todo.topic ?? <span className="text-faint">None</span>}</td>}
      <td className={cell}>
        {todo.entry_id && todo.recorded_at ? (
          <a href={entryHref(todo.entry_id)}>{shortDate(todo.recorded_at)}</a>
        ) : (
          <span className="text-muted">Added by you</span>
        )}
      </td>
      <td className={cell}>
        {todo.done_at ? (
          <span>
            {new Date(todo.done_at).toLocaleDateString([], { month: "short", day: "numeric" })}
            {todo.done_source === "entry" ? ", said in an entry" : ", ticked off"}
          </span>
        ) : due ? (
          <span className={due.overdue ? "font-bold text-warn-ink" : due.text === "Today" ? "font-bold text-warn-ink" : ""}>{due.text}</span>
        ) : (
          <button
            type="button"
            onClick={() => setEditing(true)}
            className="cursor-pointer border-0 bg-transparent p-0 text-[15px] text-accent hover:underline"
          >
            Set a date
          </button>
        )}
      </td>
    </tr>
  );
}
