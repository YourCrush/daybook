import { api, type Status } from "./api";
import { DialogProvider } from "./components/Confirm";
import { Sidebar } from "./components/Sidebar";
import { usePolled } from "./hooks";
import ChatPage from "./pages/Chat";
import EntryPage from "./pages/Entry";
import FollowUpPage from "./pages/FollowUp";
import MoodPage from "./pages/Mood";
import RollupsPage from "./pages/Rollups";
import SearchPage from "./pages/Search";
import SettingsPage from "./pages/Settings";
import TodayPage from "./pages/Today";
import TodosPage from "./pages/Todos";
import TidyPage from "./pages/Tidy";
import TopicsPage from "./pages/Topics";
import TrashPage from "./pages/Trash";
import { useRoute } from "./router";

export default function App() {
  const { parts, params } = useRoute();
  const { data: status, refresh: refreshStatus } = usePolled(() => api.get<Status>("/api/status"), 2500);
  const page = parts[0] ?? "today";

  let content;
  let active = page;
  let wide = false;
  if (page === "entry" && parts[1]) {
    const seg = params.get("seg");
    content = <EntryPage key={parts[1]} id={parts[1]} segment={seg != null ? Number(seg) : null} />;
    active = "today";
  } else if (page === "followup" && parts[1]) {
    content = <FollowUpPage key={parts[1]} id={parts[1]} />;
    active = "today";
  } else if (page === "settings") {
    content = <SettingsPage status={status} onChange={refreshStatus} />;
  } else if (page === "topics") {
    const id = params.get("id");
    content = <TopicsPage selectedId={id ? Number(id) : null} view={params.get("view") === "tree" ? "tree" : "graph"} />;
    wide = true;
  } else if (page === "search") {
    content = <SearchPage params={params} />;
  } else if (page === "chat") {
    content = <ChatPage local={status?.ai === "local"} chatId={parts[1] ? Number(parts[1]) : null} prefill={params.get("ask")} />;
  } else if (page === "tidy") {
    content = <TidyPage local={status?.ai === "local"} />;
    active = "topics";
  } else if (page === "trash") {
    content = <TrashPage />;
  } else if (page === "mood") {
    content = <MoodPage />;
  } else if (page === "rollups") {
    const id = params.get("id");
    content = <RollupsPage selectedId={id ? Number(id) : null} />;
  } else if (page === "todos") {
    content = <TodosPage />;
  } else {
    active = "today";
    content = <TodayPage status={status} autoRecord={params.has("record")} onChange={refreshStatus} />;
  }

  return (
    <DialogProvider>
      <div className="flex min-h-screen">
        <div className="w-[232px] flex-none border-r border-line bg-sidebar">
          <Sidebar active={active} status={status} onChange={refreshStatus} />
        </div>
        <main className="min-w-0 flex-1 px-12 pt-10 pb-16">
          <div className={`mx-auto flex flex-col gap-7 ${wide ? "max-w-[1280px]" : "max-w-[1120px]"}`}>{content}</div>
        </main>
      </div>
    </DialogProvider>
  );
}
