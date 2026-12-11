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
  due_date: string | null;
  done_at: string | null;
  entry_id?: string;
  recorded_at?: string;
  topic?: string | null;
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
}

export interface TodayData {
  date: string;
  entries: EntrySummary[];
  topics: (TopicRef & { mentions: number; is_new: number })[];
  open_todos: Todo[];
  open_todo_count: number;
}

export interface Status {
  version: string;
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
  models: { correction: string; understanding: string };
  anthropic_base_url: string;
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

export interface TopicListItem {
  id: number;
  name: string;
  kind: string;
  description: string | null;
  parent: string | null;
  entry_count: number;
}
