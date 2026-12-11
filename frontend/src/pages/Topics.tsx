import { api, type TopicListItem } from "../api";
import { Panel } from "../components/ui";
import { usePolled } from "../hooks";

const KIND_LABEL: Record<string, string> = { person: "People", place: "Places", project: "Projects", topic: "Topics" };

// A simple list for now. The tree, graph view and topic pages come in phase 2.
export default function TopicsPage() {
  const { data } = usePolled(() => api.get<TopicListItem[]>("/api/topics"), 30000);
  const topics = data ?? [];
  const groups = ["project", "topic", "person", "place"].map((kind) => ({
    kind,
    items: topics.filter((t) => t.kind === kind),
  }));

  return (
    <>
      <header>
        <h1 className="m-0 font-serif text-[40px] leading-[1.15] font-medium tracking-[-0.015em]">Topics</h1>
        <p className="mt-1.5 mb-0 text-[15px] text-muted">
          {topics.length ? `${topics.length} topics so far, grown from what you've talked about.` : "Topics appear here as Daybook files your entries."}
        </p>
      </header>
      <div className="flex flex-wrap items-start gap-5">
        {groups
          .filter((g) => g.items.length)
          .map((g) => (
            <Panel key={g.kind} className="min-w-[300px] flex-1 px-6 py-[22px]">
              <h2 className="mt-0 mb-3 text-[17px] font-semibold">{KIND_LABEL[g.kind]}</h2>
              <ul className="m-0 flex list-none flex-col p-0">
                {g.items.map((t, i) => (
                  <li key={t.id} className={`flex justify-between gap-3 py-[9px] text-[15px] ${i ? "border-t border-line-soft" : ""}`}>
                    <span>
                      {t.parent && <span className="text-muted">{t.parent} / </span>}
                      <span title={t.description ?? undefined}>{t.name}</span>
                    </span>
                    <span className="flex-none text-[13px] text-muted">
                      {t.entry_count} {t.entry_count === 1 ? "entry" : "entries"}
                    </span>
                  </li>
                ))}
              </ul>
            </Panel>
          ))}
      </div>
    </>
  );
}
