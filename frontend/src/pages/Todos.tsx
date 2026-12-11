import { api, type Todo } from "../api";
import { Panel } from "../components/ui";
import { usePolled } from "../hooks";
import { TodoCheck } from "./Today";

export default function TodosPage() {
  const { data, refresh } = usePolled(() => api.get<Todo[]>("/api/todos"), 30000);
  const todos = data ?? [];
  return (
    <>
      <header>
        <h1 className="m-0 font-serif text-[40px] leading-[1.15] font-medium tracking-[-0.015em]">To-dos</h1>
        <p className="mt-1.5 mb-0 text-[15px] text-muted">
          {todos.length ? `${todos.length} open, pulled from your entries.` : "Nothing open. To-dos you mention in an entry show up here."}
        </p>
      </header>
      {todos.length > 0 && (
        <Panel className="flex flex-col gap-4 px-6 py-[22px]">
          {todos.map((t) => (
            <TodoCheck key={t.id} todo={t} onChange={refresh} />
          ))}
        </Panel>
      )}
    </>
  );
}
