// Talks to the local Daybook backend. Every request carries the per-launch
// token that the app passed in the window URL (#token=...).

const TOKEN_KEY = "daybook-token";

export function captureToken() {
  const match = window.location.hash.match(/token=([^&]+)/);
  if (match) {
    sessionStorage.setItem(TOKEN_KEY, decodeURIComponent(match[1]));
    history.replaceState(null, "", "#/");
  }
}

export function token(): string {
  return sessionStorage.getItem(TOKEN_KEY) ?? (import.meta.env.DEV ? "dev" : "");
}

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const init: RequestInit = { method, headers: { "X-Daybook-Token": token() } };
  if (body instanceof FormData) {
    init.body = body;
  } else if (body !== undefined) {
    (init.headers as Record<string, string>)["Content-Type"] = "application/json";
    init.body = JSON.stringify(body);
  }
  const res = await fetch(path, init);
  if (!res.ok) {
    let message = `${res.status} ${res.statusText}`;
    try {
      const data = await res.json();
      if (typeof data.detail === "string") message = data.detail;
    } catch {
      /* not JSON */
    }
    throw new ApiError(res.status, message);
  }
  return res.json() as Promise<T>;
}

export const api = {
  get: <T,>(path: string) => request<T>("GET", path),
  post: <T,>(path: string, body?: unknown) => request<T>("POST", path, body ?? {}),
  put: <T,>(path: string, body?: unknown) => request<T>("PUT", path, body),
  patch: <T,>(path: string, body?: unknown) => request<T>("PATCH", path, body),
  del: <T,>(path: string) => request<T>("DELETE", path),
  audioUrl: (entryId: string) => `/api/entries/${entryId}/audio?token=${encodeURIComponent(token())}`,
};

// ---- types (mirror the backend's JSON) ------------------------------------

export type EntryStatus =
  | "queued"
  | "transcribing"
  | "correcting"
  | "understanding"
  | "done"
  | "failed"
  | "needs_api_key";

export interface TopicRef {
  id: number;
  name: string;
  kind: "topic" | "person" | "place" | "project";
}

export interface EntrySummary {
  id: string;
  recorded_at: string;
  source: "mic" | "upload";
  original_filename: string | null;
  duration_s: number | null;
  waveform: number[] | null;
  status: EntryStatus;
  failed_stage: string | null;
  error: string | null;
  title: string | null;
  summary: string | null;
  mood_valence: number | null;
  mood_label: string | null;
  topics: TopicRef[];
}

export interface Segment {
  idx: number;
  text: string;
  start_s: number | null;
  end_s: number | null;
}

export interface Todo {
  id: number;
  text: string;
  notes: string | null;
  due_date: string | null;
  done_at: string | null;
  done_source: "ticked" | "entry" | null;
  created_at: string;
  entry_id: string | null;
  entry_title: string | null;
  recorded_at: string | null;
  topic_id: number | null;
  topic: string | null;
  suggested_done_entry: string | null;
  suggested_done_quote: string | null;
  suggested_done_at: string | null;
}

export interface TodoOverview {
  open: Todo[];
  done: Todo[];
  today: string;
}

export interface EntryDetail extends EntrySummary {
  language: string | null;
  key_points: string[];
  people: string[];
  corrections: { heard: string; corrected: string; reason: string }[];
  transcript: string | null;
  has_audio: boolean;
  audio_expires_at: string | null;
  audio_deleted_at: string | null;
  deleted_at: string | null;
  segments: Segment[];
  topics: (TopicRef & { parent: string | null; excerpt: string | null; start_s: number | null; entry_count: number })[];
  todos: Todo[];
  related: { id: string; title: string; recorded_at: string; shared: number }[];
  followups: Followup[];
  vocabulary_suggestions?: VocabSuggestion[];
}

export interface Followup {
  id: number;
  idx: number;
  question: string;
  about: string | null;
  start_s: number | null;
  answer: string | null;
  status: "open" | "answered" | "skipped";
  answered_at: string | null;
}

export interface PendingFollowups {
  entry_id: string;
  title: string | null;
  recorded_at: string;
  open_questions: number;
  first_question: string;
}

export interface VocabSuggestion {
  heard: string;
  corrected: string;
  known_term: boolean;
}

export interface TodayData {
  date: string;
  entries: EntrySummary[];
  topics: (TopicRef & { mentions: number; is_new: number })[];
  followups: PendingFollowups[];
  open_todos: Todo[];
  open_todo_count: number;
}

export interface Status {
  version: string;
  ai: "claude" | "local";
  ai_ready: boolean;
  local_ai: { model: string; ready: boolean; loaded: boolean; loading: boolean } | null;
  api_key: string | null;
  transcriber: { engine: string; loaded: boolean; loading: boolean; device?: string | null };
  recorder: RecorderStatus;
  processing: number;
  waiting_for_key: number;
  data_dir: string;
  audio_retention_days: number;
}

export interface RecorderStatus {
  recording: boolean;
  elapsed_s: number;
  level: number;
  error: string | null;
}

export interface Settings {
  microphone: string | null;
  transcriber: string;
  language: string | null;
  unload_after_minutes: number;
  audio_retention_days: number;
  topic_strictness: number;
  ai: "claude" | "local";
  local_model: string;
  models: { correction: string; understanding: string; topics: string; chat: string; rollups: string };
  embedder: string;
  anthropic_base_url: string;
  followups: "off" | "on" | "long";
  rollups: { daily: boolean; weekly: boolean; monthly: boolean };
  backup: { folder: string | null; every: "off" | "daily" | "weekly"; keep: number; include_audio: boolean };
  hotkey: "off" | "ctrl+alt+d" | "ctrl+alt+r" | "ctrl+shift+space";
  close_to_tray: boolean;
  speak_questions: boolean;
}

export interface LocalModel {
  key: string;
  label: string;
  bytes: number;
  needs: string;
  about: string;
  installed: boolean;
  partial_bytes: number;
}

export interface LocalAi {
  supported: boolean;
  models: LocalModel[];
  suggested: string;
  hardware: { gpu: string | null; gpu_memory_gb: number | null; memory_gb: number | null };
  free_bytes: number;
  download: { model: string; stage: "downloading" | "checking"; done: number; total: number } | null;
  error: { model: string; message: string } | null;
  ai: "claude" | "local";
  model: string;
}

export interface DesktopStatus {
  platform: string;
  has_window: boolean;
  tray: boolean;
  hotkey: "ok" | "in_use" | "needs_permission" | "unavailable" | "off" | "starting";
  hotkey_label?: string | null;
  hotkey_choices?: { id: Settings["hotkey"]; label: string }[];
  can_restart: boolean;
}

export interface BackupInfo {
  name: string;
  created: string;
  bytes: number;
}

export interface BackupStatus {
  settings: Settings["backup"];
  last_at: string | null;
  last_error: string | null;
  backups: BackupInfo[];
  pending_restore: { backup: string; staged_at: string } | null;
  restore_failed: { message: string; at: string } | null;
  can_browse: boolean;
}

export interface Microphone {
  index: number;
  name: string;
  hostapi: string;
  default: boolean;
}

export interface VocabWord {
  id: number;
  term: string;
  sounds_like: string[];
  note: string | null;
}

export type TopicKind = "topic" | "person" | "place" | "project";

export interface TopicListItem {
  id: number;
  name: string;
  kind: TopicKind;
  description: string | null;
  parent_id: number | null;
  parent: string | null;
  entry_count: number;
  recent_count: number;
  last_mentioned: string | null;
}

export interface TopicGraph {
  nodes: TopicListItem[];
  edges: { source: number; target: number; kind: "parent" | "cooccur" | "related"; weight: number }[];
  entry_count: number;
  first_date: string | null;
}

export interface TopicMention {
  entry_id: string;
  title: string | null;
  recorded_at: string;
  mood_valence: number | null;
  mood_label: string | null;
  excerpt: string | null;
  start_s: number | null;
  via: string | null;
}

export interface TopicDetail {
  id: number;
  name: string;
  kind: TopicKind;
  description: string | null;
  parent_id: number | null;
  summary: string | null;
  summary_stale: boolean;
  breadcrumb: { id: number; name: string }[];
  children: (TopicRef & { entry_count: number })[];
  related: (TopicRef & { weight: number })[];
  aliases: string[];
  entry_count: number;
  first_mentioned: string | null;
  last_mentioned: string | null;
  mentions: TopicMention[];
}

export interface SearchResult {
  id: string;
  title: string | null;
  recorded_at: string;
  mood_valence: number | null;
  mood_label: string | null;
  original_filename: string | null;
  match: "word" | "meaning";
  snippet: string;
  segment: number | null;
  start_s: number | null;
  topics: TopicRef[];
}

export interface SearchResponse {
  query: string;
  terms: string[];
  results: SearchResult[];
  topics: (TopicRef & { entry_count: number })[];
}

export interface Citation {
  entry_id: string;
  title: string | null;
  recorded_at: string;
  segment: number | null;
  start_s: number | null;
  cited_text: string;
}

export interface ChatMessage {
  id: number;
  role: "user" | "assistant";
  status: "working" | "done" | "failed";
  error: string | null;
  created_at: string;
  display: {
    blocks: { text: string; citations: Citation[] }[];
    steps?: string[];
    entries_used?: string[];
  } | null;
}

export interface ChatSummary {
  id: number;
  title: string;
  pinned: number;
  created_at: string;
  updated_at: string;
}

export interface ChatDetail extends ChatSummary {
  messages: ChatMessage[];
}
