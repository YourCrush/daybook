import { useEffect, useRef, useState } from "react";
import Markdown, { defaultUrlTransform } from "react-markdown";
import remarkGfm from "remark-gfm";
import { api, type ChatDetail, type ChatMessage, type ChatSummary, type Citation } from "../api";
import { useDialogs } from "../components/Confirm";
import { Button, Spinner } from "../components/ui";
import { clock, isoToday } from "../format";
import { usePolled } from "../hooks";
import { entryHref, go } from "../router";

const SUGGESTIONS = [
  "What did I tell myself I'd do this week?",
  "How has my mood been lately?",
  "What's been on my mind most this month?",
];

export default function ChatPage({ local, chatId, prefill }: { local: boolean; chatId: number | null; prefill: string | null }) {
  const { data: chats, refresh: refreshChats } = usePolled(() => api.get<ChatSummary[]>("/api/chats"), 15000);
  const [chat, setChat] = useState<ChatDetail | null>(null);
  const [draft, setDraft] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const { confirm, toast } = useDialogs();
  const sentPrefill = useRef<string | null>(null);
  const bottom = useRef<HTMLDivElement>(null);

  const working = chat?.messages.some((m) => m.status === "working") ?? false;

  // Load the open chat, and keep polling while Claude is answering.
  useEffect(() => {
    if (chatId == null) {
      setChat(null);
      return;
    }
    let cancelled = false;
    let timer = 0;
    const load = async () => {
      try {
        const c = await api.get<ChatDetail>(`/api/chats/${chatId}`);
        if (cancelled) return;
        setChat(c);
        if (c.messages.some((m) => m.status === "working")) timer = window.setTimeout(load, 700);
        else refreshChats();
      } catch (e) {
        if (!cancelled) setError(e instanceof Error ? e.message : String(e));
      }
    };
    load();
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [chatId, sending]);

  useEffect(() => {
    bottom.current?.scrollIntoView({ block: "end", behavior: "smooth" });
  }, [chat?.messages.length, working]);

  const ask = async (question: string) => {
    const q = question.trim();
    if (!q || sending || working) return;
    setSending(true);
    setError(null);
    try {
      const r = await api.post<{ chat_id: number }>("/api/chats/ask", { question: q, chat_id: chatId });
      setDraft("");
      if (r.chat_id !== chatId) window.location.replace(`#/chat/${r.chat_id}`);
      refreshChats();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSending(false);
    }
  };

  // "Ask about ..." from Search opens a new chat with the question already asked.
  useEffect(() => {
    if (prefill && chatId == null && sentPrefill.current !== prefill) {
      sentPrefill.current = prefill;
      ask(`What do my notes say about “${prefill}”?`);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [prefill, chatId]);

  const pinned = (chats ?? []).filter((c) => c.pinned);
  const earlier = (chats ?? []).filter((c) => !c.pinned);

  const trash = async () => {
    if (!chat) return;
    const ok = await confirm({
      title: "Move this chat to Trash?",
      body: "It leaves your chat list, but nothing is deleted. You can undo this right away.",
      confirmLabel: "Move to Trash",
    });
    if (!ok) return;
    await api.del(`/api/chats/${chat.id}`);
    toast("Chat moved to Trash.", {
      label: "Undo",
      run: async () => {
        await api.post(`/api/chats/${chat.id}/restore`);
        refreshChats();
        go(`chat/${chat.id}`);
      },
    });
    refreshChats();
    go("chat");
  };

  const togglePin = async () => {
    if (!chat) return;
    setChat(await api.patch<ChatDetail>(`/api/chats/${chat.id}`, { pinned: !chat.pinned }));
    refreshChats();
  };

  const lastQuestion = [...(chat?.messages ?? [])].reverse().find((m) => m.role === "user")?.display?.blocks[0]?.text;

  return (
    <div className="flex flex-wrap items-start gap-6">
      <nav aria-labelledby="hist-h" className="flex flex-[1_1_220px] flex-col gap-1.5">
        <h1 id="hist-h" className="mt-0 mb-2.5 font-serif text-[32px] leading-[1.15] font-medium">
          Chat
        </h1>
        <Button onClick={() => go("chat")} className="mb-3">
          New chat
        </Button>
        {pinned.length > 0 && <div className="px-2.5 text-[13px] font-semibold text-muted">Pinned</div>}
        {pinned.map((c) => (
          <HistoryLink key={c.id} c={c} active={c.id === chatId} />
        ))}
        {earlier.length > 0 && <div className="mt-2.5 px-2.5 text-[13px] font-semibold text-muted">Earlier</div>}
        {earlier.map((c) => (
          <HistoryLink key={c.id} c={c} active={c.id === chatId} />
        ))}
        {chats && chats.length === 0 && <p className="m-0 px-2.5 text-sm text-muted">Your chats are saved here.</p>}
      </nav>

      <section
        aria-label="Conversation"
        className="flex min-w-0 flex-[4_1_560px] flex-col gap-[22px] rounded-[20px] bg-panel px-9 py-[30px]"
      >
        {chat && (
          <div className="-mt-1 flex flex-wrap items-center justify-between gap-3 border-b border-line-soft pb-4">
            <h2 className="m-0 min-w-0 text-[15px] font-semibold text-[#46535A]">{chat.title}</h2>
            <div className="flex gap-1">
              <Button variant="ghost" onClick={togglePin}>
                {chat.pinned ? "Unpin" : "Pin"}
              </Button>
              <Button variant="ghost" onClick={trash}>
                Move to Trash
              </Button>
            </div>
          </div>
        )}

        {!chat && chatId == null && (
          <div className="flex flex-col gap-2 py-2">
            <h2 className="m-0 font-serif text-2xl font-medium">Ask about your notes</h2>
            <p className="m-0 max-w-[60ch] text-[15px] leading-normal text-body">
              {local
                ? "A model on this computer searches your entries, topics, to-dos and mood, and answers with links to the lines it used. Nothing is sent anywhere. It can be wrong, so check the links."
                : "Claude searches your entries, topics, to-dos and mood, and answers with links to the exact lines it used. Each answer costs a few cents of Claude API usage."}
            </p>
          </div>
        )}

        {chat?.messages.map((m) =>
          m.role === "user" ? (
            <div
              key={m.id}
              className="max-w-[70%] self-end rounded-[18px_18px_4px_18px] bg-ink px-[18px] py-3 text-base leading-normal whitespace-pre-wrap text-white"
            >
              {m.display?.blocks[0]?.text}
            </div>
          ) : (
            <Answer key={m.id} m={m} onRetry={lastQuestion ? () => ask(lastQuestion) : undefined} />
          ),
        )}
        <div ref={bottom} />

        <div className="mt-2 flex flex-col gap-3 border-t border-line-soft pt-[22px]">
          {!chat && (
            <div className="flex flex-wrap gap-2 text-sm">
              {SUGGESTIONS.map((s) => (
                <button
                  key={s}
                  type="button"
                  onClick={() => ask(s)}
                  className="cursor-pointer rounded-full border-0 bg-ground px-3.5 py-[7px] text-ink hover:bg-line-soft"
                >
                  {s}
                </button>
              ))}
            </div>
          )}
          {error && <p className="m-0 text-sm text-danger">{error}</p>}
          <form
            className="flex items-end gap-2.5 rounded-[18px] border border-[#B9C3C5] py-2.5 pr-2.5 pl-[18px] focus-within:border-accent"
            onSubmit={(ev) => {
              ev.preventDefault();
              ask(draft);
            }}
          >
            <label htmlFor="ask" className="sr-only">
              Ask about your notes
            </label>
            <textarea
              id="ask"
              rows={2}
              value={draft}
              onChange={(ev) => setDraft(ev.target.value)}
              onKeyDown={(ev) => {
                if (ev.key === "Enter" && !ev.shiftKey) {
                  ev.preventDefault();
                  ask(draft);
                }
              }}
              placeholder={chat ? "Ask a follow-up" : "Ask about your notes"}
              className="min-w-0 flex-1 resize-none border-0 bg-transparent py-2 text-base leading-normal text-ink outline-none"
            />
            <Button type="submit" variant="primary" disabled={!draft.trim() || sending || working} className="h-11 px-5">
              Ask
            </Button>
          </form>
        </div>
      </section>
    </div>
  );
}

function HistoryLink({ c, active }: { c: ChatSummary; active: boolean }) {
  return (
    <a
      href={`#/chat/${c.id}`}
      aria-current={active ? "page" : undefined}
      className={`truncate rounded-lg px-2.5 py-2 text-sm text-ink no-underline hover:bg-sidebar hover:text-ink ${
        active ? "bg-panel font-semibold hover:bg-panel" : ""
      }`}
    >
      {c.title}
    </a>
  );
}

function Answer({ m, onRetry }: { m: ChatMessage; onRetry?: () => void }) {
  const [copied, setCopied] = useState(false);
  const steps = m.display?.steps ?? [];

  if (m.status === "failed") {
    return (
      <div className="flex flex-wrap items-center gap-3 rounded-[14px] bg-danger-soft px-[18px] py-3.5 text-[15px] text-danger">
        <span className="flex-1">{m.error ?? "Something went wrong."}</span>
        {onRetry && <Button onClick={onRetry}>Try again</Button>}
      </div>
    );
  }

  if (m.status === "working") {
    const partial = m.display?.blocks[0]?.text ?? "";
    return (
      <div className="flex max-w-[64ch] flex-col gap-3" aria-live="polite">
        <div className="flex items-center gap-2.5 text-sm text-muted">
          <Spinner />
          {steps.length ? steps[steps.length - 1] : "Thinking…"}
        </div>
        {partial && (
          <div className="chat-answer font-serif text-base leading-[1.7]">
            <Markdown remarkPlugins={[remarkGfm]}>{partial}</Markdown>
          </div>
        )}
      </div>
    );
  }

  const blocks = m.display?.blocks ?? [];
  const citations: Citation[] = [];
  // Put each block's citation chips right after its text (before any trailing line break).
  const markdown = blocks
    .map((b) => {
      if (!b.citations.length) return b.text;
      const chips = b.citations
        .map((c) => {
          citations.push(c);
          return `[${citeLabel(c.recorded_at)}](cite:${citations.length - 1})`;
        })
        .join(" ");
      const body = b.text.trimEnd();
      return `${body} ${chips}${b.text.slice(body.length)}`;
    })
    .join("");
  const plain = blocks.map((b) => b.text).join("");
  const used = m.display?.entries_used?.length ?? 0;

  return (
    <div className="flex max-w-[64ch] flex-col gap-3">
      <div className="chat-answer font-serif text-base leading-[1.7]">
        <Markdown
          remarkPlugins={[remarkGfm]}
          urlTransform={(url) => (url.startsWith("cite:") ? url : defaultUrlTransform(url))}
          components={{
            // Never load images from an answer: an image address could carry journal
            // text to another site. Show the description instead.
            img: ({ alt }) => (alt ? <span>[{alt}]</span> : null),
            a: ({ href, children }) => {
              if (href?.startsWith("cite:")) {
                const c = citations[Number(href.slice(5))];
                if (!c) return null;
                return (
                  <a
                    href={entryHref(c.entry_id, c.segment)}
                    title={`${c.title ?? "Entry"}: “${c.cited_text}”`}
                    className="ml-1 inline-block rounded-full bg-accent-soft px-2 py-px align-[2px] font-sans text-xs font-semibold text-accent-dark no-underline hover:bg-[#d3dcf7]"
                  >
                    {children}
                  </a>
                );
              }
              return (
                <a href={href} target="_blank" rel="noreferrer">
                  {children}
                </a>
              );
            },
          }}
        >
          {markdown}
        </Markdown>
      </div>
      <div className="mt-1 flex flex-wrap items-center gap-2 font-sans">
        <Button
          className="h-[34px] px-3.5 text-[13px]"
          onClick={async () => {
            await navigator.clipboard.writeText(plain);
            setCopied(true);
            window.setTimeout(() => setCopied(false), 1500);
          }}
        >
          {copied ? "Copied" : "Copy"}
        </Button>
        {used > 0 && (
          <span className="text-[13px] text-muted">
            Used {used} {used === 1 ? "entry" : "entries"}
          </span>
        )}
      </div>
    </div>
  );
}

function citeLabel(iso: string): string {
  const d = new Date(iso);
  if (iso.slice(0, 10) === isoToday()) return `Today, ${clock(iso)}`;
  const sameYear = d.getFullYear() === new Date().getFullYear();
  return d.toLocaleDateString([], { month: "short", day: "numeric", ...(sameYear ? {} : { year: "numeric" }) });
}
