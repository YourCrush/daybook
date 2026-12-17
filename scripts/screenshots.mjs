// Capture the README screenshots from a running Daybook with demo data.
//
//   uv run python scripts/demo_data.py C:\path\to\demo
//   $env:DAYBOOK_DATA_DIR = 'C:\path\to\demo'; $env:DAYBOOK_DEV_TOKEN = 'dev'
//   uv run daybook --browser --port 8766
//   node scripts/screenshots.mjs http://127.0.0.1:8766 dev docs/screenshots
//
// Uses Chrome or Edge in headless mode over the DevTools protocol (Node 22+, no
// packages). The API key hint and data folder are replaced in what the page sees,
// so they never end up in an image. The recording screen is simulated in the
// page; the microphone is never opened.

import { spawn } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";

const [base, token, outDir = "docs/screenshots"] = process.argv.slice(2);
if (!base || !token) {
  console.error("Usage: node scripts/screenshots.mjs <base url> <token> [output folder]");
  process.exit(1);
}
const WIDTH = 1280;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const browsers = [
  "C:/Program Files/Google/Chrome/Application/chrome.exe",
  "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
  "/usr/bin/google-chrome",
];
const exe = browsers.find(existsSync);
if (!exe) throw new Error("Couldn't find Chrome or Edge.");

async function api(path) {
  const r = await fetch(base + path, { headers: { "X-Daybook-Token": token } });
  return r.json();
}

// ---- what to capture --------------------------------------------------------

const entries = await api("/api/entries?days=365");
const list = Array.isArray(entries) ? entries : entries.entries;
const entryId = (title) => list.find((e) => e.title === title)?.id;
const topics = await api("/api/topics");
const topicId = (name) => topics.find((t) => t.name === name)?.id;

const clickText = (text) => `(() => {
  const all = [...document.querySelectorAll("button, a")];
  const el = all.find((b) => b.textContent.trim() === ${JSON.stringify(text)}) ?? all.find((b) => b.textContent.trim().startsWith(${JSON.stringify(text)}));
  if (!el) throw new Error("No button: " + ${JSON.stringify(text)});
  el.click();
})()`;

const scrollToHeading = (text) => `(() => {
  const el = [...document.querySelectorAll("h2")].find((h) => h.textContent.trim() === ${JSON.stringify(text)});
  if (!el) throw new Error("No heading: " + ${JSON.stringify(text)});
  el.closest("section, div").scrollIntoView({ block: "start" });
  window.scrollBy(0, -24);
})()`;

const shots = [
  { name: "today", hash: "#/", height: 900 },
  { name: "recording", hash: "#/", height: 640, mock: "recording", wait: 3500 },
  { name: "entry", hash: `#/entry/${entryId("Nervous about Tuesday's cutover")}`, height: 980 },
  { name: "followup", hash: `#/followup/${entryId("Before the big week")}`, height: 760 },
  { name: "topics-graph", hash: "#/topics", height: 860, wait: 4000 },
  { name: "topic-detail", hash: `#/topics?id=${topicId("Northwind migration")}&view=tree`, height: 900 },
  { name: "search", hash: "#/search?q=northwind", height: 860 },
  { name: "chat", hash: "#/chat/1", height: 800 },
  { name: "todos", hash: "#/todos", height: 900 },
  { name: "todo-editor", hash: "#/todos", height: 800, then: clickText("Order the framed Lake Wren print") },
  { name: "mood", hash: "#/mood", height: 940 },
  { name: "rollups", hash: "#/rollups?id=1", height: 1000 },
  { name: "rollup-confirm", hash: "#/rollups?id=1", height: 640, then: clickText("This week so far") },
  { name: "tidy", hash: "#/tidy", height: 720 },
  { name: "trash", hash: "#/trash", height: 560 },
  { name: "settings", hash: "#/settings", height: 1100 },
  { name: "local-ai", hash: "#/settings", height: 700, mock: "local-ai" },
  { name: "backup", hash: "#/settings", height: 820, then: scrollToHeading("Backup") },
];

// ---- the page-side patch ------------------------------------------------------

const patch = `(() => {
  const realFetch = window.fetch.bind(window);
  if (window.speechSynthesis) window.speechSynthesis.speak = () => {};
  const scrub = (v) => {
    if (Array.isArray(v)) return v.map(scrub);
    if (v && typeof v === "object") {
      for (const k of Object.keys(v)) {
        if (k === "api_key" && v[k]) v[k] = "sk-ant-…demo";
        else if (k === "data_dir") v[k] = "C:\\\\Users\\\\you\\\\Daybook";
        else if (k === "folder" && typeof v[k] === "string") v[k] = "E:\\\\Daybook backups";
        else if (k === "pending_restore") v[k] = null;
        else v[k] = scrub(v[k]);
      }
    }
    return v;
  };
  const json = (data) => new Response(JSON.stringify(data), { headers: { "content-type": "application/json" } });
  const started = Date.now();
  window.fetch = async (input, init) => {
    const url = new URL(typeof input === "string" ? input : input.url, location.href);
    const method = (init && init.method) || "GET";
    if (sessionStorage.getItem("mock") === "recording") {
      if (url.pathname === "/api/recording" && method === "GET") {
        const t = (Date.now() - started) / 1000;
        return json({ recording: true, elapsed_s: 94 + t, level: 0.25 + 0.55 * Math.abs(Math.sin(t * 2.3)) * Math.random(), error: null });
      }
      if (url.pathname.startsWith("/api/recording")) return json({ recording: true, elapsed_s: 94, level: 0.4, error: null });
    }
    if (url.pathname === "/api/desktop") {
      const label = (id) => ({ "ctrl+alt+d": "Ctrl+Alt+D", "ctrl+alt+r": "Ctrl+Alt+R", "ctrl+shift+space": "Ctrl+Shift+Space" })[id];
      return json({
        platform: "win32", has_window: true, tray: true, hotkey: "ok", hotkey_label: "Ctrl+Alt+D", can_restart: true,
        hotkey_choices: ["ctrl+alt+d", "ctrl+alt+r", "ctrl+shift+space"].map((id) => ({ id, label: label(id) })),
      });
    }
    // The local option, partway through a download. Nothing is downloaded.
    if (sessionStorage.getItem("mock") === "local-ai" && url.pathname === "/api/local-ai") {
      const data = await (await realFetch(input, init)).json();
      const m = data.models.find((x) => x.key === "gemma-4-12b");
      data.hardware = { gpu: "NVIDIA GeForce RTX 4070", gpu_memory_gb: 12, memory_gb: 32 };
      Object.assign(data, { suggested: m.key, free_bytes: 412e9, ai: "local", supported: true });
      data.download = { model: m.key, stage: "downloading", done: 3.1e9, total: m.bytes };
      return json(data);
    }
    const res = await realFetch(input, init);
    if (!(res.headers.get("content-type") || "").includes("json")) return res;
    const data = scrub(await res.clone().json());
    if (url.pathname === "/api/backup") data.can_browse = true;
    // Never read follow-up questions aloud while taking screenshots.
    if (url.pathname === "/api/settings") data.speak_questions = false;
    if (sessionStorage.getItem("mock") === "local-ai" && url.pathname === "/api/settings") Object.assign(data, { ai: "local", local_model: "gemma-4-12b" });
    if (sessionStorage.getItem("mock") === "local-ai" && url.pathname === "/api/status") Object.assign(data, { ai: "local", ai_ready: false });
    if (sessionStorage.getItem("mock") === "recording" && url.pathname === "/api/status")
      data.recorder = { recording: true, elapsed_s: 94, level: 0.4, error: null };
    return new Response(JSON.stringify(data), { status: res.status, headers: res.headers });
  };
})();`;

// ---- DevTools plumbing ------------------------------------------------------------

const profile = mkdtempSync(join(tmpdir(), "daybook-shots-"));
const chrome = spawn(exe, [
  "--headless=new", "--remote-debugging-port=0", `--user-data-dir=${profile}`, "--no-first-run",
  "--hide-scrollbars", "--force-color-profile=srgb", "--font-render-hinting=none", "about:blank",
], { stdio: "ignore" });

let port;
for (let i = 0; i < 100 && !port; i++) {
  await sleep(100);
  try {
    port = readFileSync(join(profile, "DevToolsActivePort"), "utf8").split("\n")[0];
  } catch {}
}
const targets = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
const ws = new WebSocket(targets.find((t) => t.type === "page").webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener("open", r, { once: true }));
let nextId = 0;
const pending = new Map();
ws.addEventListener("message", (m) => {
  const msg = JSON.parse(m.data);
  if (msg.id && pending.has(msg.id)) {
    const { ok, fail } = pending.get(msg.id);
    pending.delete(msg.id);
    msg.error ? fail(new Error(msg.error.message)) : ok(msg.result);
  }
});
const send = (method, params = {}) =>
  new Promise((ok, fail) => {
    const id = ++nextId;
    pending.set(id, { ok, fail });
    ws.send(JSON.stringify({ id, method, params }));
  });
const evaluate = async (expression) => {
  const r = await send("Runtime.evaluate", { expression, awaitPromise: true });
  if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description ?? "Script failed");
  return r.result.value;
};

await send("Page.enable");
await send("Page.addScriptToEvaluateOnNewDocument", { source: patch });

mkdirSync(outDir, { recursive: true });
try {
  for (const s of shots) {
    await send("Emulation.setDeviceMetricsOverride", { width: WIDTH, height: s.height, deviceScaleFactor: 2, mobile: false });
    // A fresh load for each shot, with the token, then go to the page.
    await send("Page.navigate", { url: `${base}/#token=${token}` });
    await sleep(800);
    await evaluate(`sessionStorage.setItem("mock", ${JSON.stringify(s.mock ?? "")})`);
    // Reload every time: changing only the hash keeps the page (and any open dialog).
    await send("Page.reload");
    await sleep(1000);
    await evaluate(`location.hash = ${JSON.stringify(s.hash)}`);
    await sleep(s.wait ?? 1800);
    if (s.then) {
      await evaluate(s.then);
      await sleep(900);
    }
    await evaluate("document.activeElement && document.activeElement.blur && document.activeElement.blur()");
    const { data } = await send("Page.captureScreenshot", { format: "png" });
    const file = resolve(outDir, `${s.name}.png`);
    writeFileSync(file, Buffer.from(data, "base64"));
    console.log("saved", file);
  }
} finally {
  ws.close();
  chrome.kill();
  await sleep(500);
  try {
    rmSync(profile, { recursive: true, force: true });
  } catch {}
}
