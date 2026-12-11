import { useEffect, useState } from "react";

// Tiny hash router: #/today, #/entry/<id>, #/settings, ...
export function useRoute(): string[] {
  const read = () => (window.location.hash.replace(/^#\/?/, "") || "today").split("/");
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
