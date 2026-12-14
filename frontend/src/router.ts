import { useEffect, useState } from "react";

// Tiny hash router: #/today, #/entry/<id>?seg=4, #/topics?id=3, #/search?q=...
export interface Route {
  parts: string[];
  params: URLSearchParams;
}

function read(): Route {
  const raw = window.location.hash.replace(/^#\/?/, "") || "today";
  const [path, query = ""] = raw.split("?");
  return { parts: path.split("/").filter(Boolean), params: new URLSearchParams(query) };
}

export function useRoute(): Route {
  const [route, setRoute] = useState(read);
  useEffect(() => {
    const onChange = () => setRoute(read());
    window.addEventListener("hashchange", onChange);
    return () => window.removeEventListener("hashchange", onChange);
  }, []);
  return route;
}

export function go(path: string) {
  window.location.hash = path.startsWith("#") ? path : `#/${path}`;
}

export function href(path: string, params?: Record<string, string | number | boolean | null | undefined>): string {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params ?? {})) {
    if (v !== null && v !== undefined && v !== "" && v !== false) q.set(k, String(v));
  }
  const qs = q.toString();
  return `#/${path}${qs ? `?${qs}` : ""}`;
}

/** Link to an entry, optionally opened at one transcript line. */
export function entryHref(id: string, segment?: number | null): string {
  return href(`entry/${id}`, { seg: segment ?? undefined });
}
