import { api, type Status } from "./api";
import { DialogProvider } from "./components/Confirm";
import { Sidebar } from "./components/Sidebar";
import { usePolled } from "./hooks";
import EntryPage from "./pages/Entry";
import SettingsPage from "./pages/Settings";
import TodayPage from "./pages/Today";
import TodosPage from "./pages/Todos";
import TopicsPage from "./pages/Topics";
import { useRoute } from "./router";

export default function App() {
  const route = useRoute();
  const { data: status, refresh: refreshStatus } = usePolled(() => api.get<Status>("/api/status"), 2500);
  const page = route[0].split("?")[0];

  let content;
  let active = page;
  if (page === "entry" && route[1]) {
    content = <EntryPage id={route[1]} />;
    active = "today";
  } else if (page === "settings") {
    content = <SettingsPage status={status} onChange={refreshStatus} />;
  } else if (page === "topics") {
    content = <TopicsPage />;
  } else if (page === "todos") {
    content = <TodosPage />;
  } else {
    active = "today";
    content = <TodayPage status={status} autoRecord={route[0].includes("?record")} onChange={refreshStatus} />;
  }

  return (
    <DialogProvider>
      <div className="flex min-h-screen">
        <div className="w-[232px] flex-none border-r border-line bg-sidebar">
          <Sidebar active={active} status={status} />
        </div>
        <main className="min-w-0 flex-1 px-12 pt-10 pb-16">
          <div className="mx-auto flex max-w-[1120px] flex-col gap-7">{content}</div>
        </main>
      </div>
    </DialogProvider>
  );
}
