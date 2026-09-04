// Ask questions of the corpus (Phase C, Commit 3).
//
// The same streaming mechanism as the prep brief at a different scope, plus
// multi-turn. Two things on this page are deliberate and worth reading before
// changing them:
//
// 1. SCOPE IS CHOSEN ONCE, WHEN THE THREAD IS CREATED, and cannot be widened.
//    A cached prefix survives only while the bytes ahead of the breakpoint are
//    identical, so a thread that grew its own context would rebuild the prefix
//    every turn and never read the cache once — paying the write premium every
//    time and the read discount never. "Ask about something else" is a new
//    thread, which costs one row.
//
// 2. THE COST IS SHOWN BEFORE THE FIRST QUESTION. A whole-corpus thread is
//    ~494K tokens and about $2.47 on its opening turn; scoping to a couple of
//    opportunities is cents. Putting that number behind the button is how a
//    cost decision gets made deliberately rather than discovered on a bill.
//
// OWNER: Phase C — do not edit from other screens.

import { useCallback, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import Markdown from "../components/Markdown";
import { useChatStream } from "../lib/useChatStream";
import {
  createChatThread,
  estimateChatContext,
  listChatMessages,
  listChatThreads,
  listOpportunities,
  queryKeys,
} from "../lib/api";

export default function ChatPage() {
  const queryClient = useQueryClient();
  const [threadId, setThreadId] = useState<number | null>(null);
  const [draft, setDraft] = useState("");
  const [scope, setScope] = useState<number[]>([]);
  const [useRetrieval, setUseRetrieval] = useState(false);

  const threads = useQuery({ queryKey: queryKeys.chatThreads, queryFn: listChatThreads });
  const opportunities = useQuery({
    queryKey: queryKeys.opportunities(),
    queryFn: () => listOpportunities(),
  });

  const messages = useQuery({
    queryKey: queryKeys.chatMessages(threadId ?? 0),
    queryFn: () => listChatMessages(threadId as number),
    enabled: threadId !== null,
  });

  // Priced before the thread exists, so the choice is informed.
  const estimate = useQuery({
    queryKey: ["chat-estimate", scope],
    queryFn: () => estimateChatContext({ scope_opportunity_ids: scope }),
    enabled: threadId === null,
  });

  const refetchMessages = useCallback(() => {
    void queryClient.invalidateQueries({ queryKey: queryKeys.chatMessages(threadId ?? 0) });
    void queryClient.invalidateQueries({ queryKey: queryKeys.chatThreads });
  }, [queryClient, threadId]);

  const stream = useChatStream(refetchMessages);

  const startThread = useMutation({
    mutationFn: () =>
      createChatThread({
        title: scope.length === 0 ? "Whole corpus" : `${scope.length} opportunit${scope.length === 1 ? "y" : "ies"}`,
        scope_opportunity_ids: scope,
      }),
    onSuccess: (thread) => {
      setThreadId(thread.id);
      void queryClient.invalidateQueries({ queryKey: queryKeys.chatThreads });
    },
  });

  const activeThread = useMemo(
    () => threads.data?.find((t) => t.id === threadId) ?? null,
    [threads.data, threadId],
  );

  function send() {
    if (!threadId || !draft.trim()) return;
    const question = draft.trim();
    setDraft("");
    void stream.ask(threadId, question, useRetrieval);
  }

  return (
    <div className="grid grid-cols-1 gap-4 lg:grid-cols-4">
      <aside className="flex flex-col gap-3 lg:col-span-1">
        <button
          type="button"
          onClick={() => {
            setThreadId(null);
            setScope([]);
          }}
          className="rounded bg-slate-800 px-3 py-1.5 text-xs font-medium text-white"
        >
          New conversation
        </button>
        <div className="flex flex-col gap-1">
          {(threads.data ?? []).map((t) => (
            <button
              key={t.id}
              type="button"
              onClick={() => setThreadId(t.id)}
              className={`rounded px-2 py-1.5 text-left text-xs ${
                t.id === threadId ? "bg-slate-200 text-slate-900" : "text-slate-600 hover:bg-slate-100"
              }`}
            >
              <span className="block truncate font-medium">{t.title ?? `Thread ${t.id}`}</span>
              <span className="text-slate-400">
                {t.message_count} message{t.message_count === 1 ? "" : "s"}
                {t.scope_opportunity_ids.length === 0 ? " · whole corpus" : ""}
              </span>
            </button>
          ))}
        </div>
      </aside>

      <section className="lg:col-span-3">
        {threadId === null ? (
          <div className="rounded-md border border-slate-200 bg-white p-4">
            <h2 className="text-sm font-semibold text-slate-800">What should this cover?</h2>
            <p className="mt-1 text-xs text-slate-500">
              Fixed for the life of the conversation — a thread that widened its own context would
              rebuild its cached prefix every turn. Pick nothing to search everything.
            </p>

            <div className="mt-3 flex max-h-64 flex-col gap-1 overflow-y-auto">
              {(opportunities.data ?? []).map((o) => (
                <label key={o.id} className="flex items-center gap-2 text-xs text-slate-700">
                  <input
                    type="checkbox"
                    checked={scope.includes(o.id)}
                    onChange={(e) =>
                      setScope((prior) =>
                        e.target.checked ? [...prior, o.id] : prior.filter((id) => id !== o.id),
                      )
                    }
                  />
                  <span className="truncate">
                    {o.company?.name ?? "(unknown)"}
                    {o.job_title ? ` — ${o.job_title}` : ""}
                  </span>
                </label>
              ))}
            </div>

            {estimate.data && (
              <p className="mt-3 rounded border border-slate-200 bg-slate-50 p-2 text-xs text-slate-600">
                {estimate.data.notes} conversation{estimate.data.notes === 1 ? "" : "s"} ·{" "}
                {estimate.data.estimated_tokens.toLocaleString()} tokens · about $
                {estimate.data.estimated_first_turn_usd.toFixed(2)} for the first question, then
                roughly a tenth of that per follow-up while the prefix stays cached.
              </p>
            )}

            <button
              type="button"
              onClick={() => startThread.mutate()}
              disabled={startThread.isPending}
              className="mt-3 rounded bg-slate-800 px-3 py-1.5 text-xs font-medium text-white disabled:bg-slate-300"
            >
              Start
            </button>
          </div>
        ) : (
          <div className="flex flex-col gap-3">
            <div className="rounded-md border border-slate-200 bg-white p-3">
              <h2 className="text-sm font-semibold text-slate-800">
                {activeThread?.title ?? `Thread ${threadId}`}
              </h2>
              <p className="text-xs text-slate-500">
                {activeThread?.scope_opportunity_ids.length === 0
                  ? "Every conversation in the tracker."
                  : `${activeThread?.scope_opportunity_ids.length} opportunity scope.`}
              </p>
            </div>

            {stream.missingScopeIds.length > 0 && (
              <p className="rounded border border-amber-300 bg-amber-50 p-2 text-xs text-amber-900">
                {stream.missingScopeIds.length} scoped item(s) no longer exist and were skipped —
                this thread is answering a narrower question than it was created with.
              </p>
            )}

            <div className="flex flex-col gap-3">
              {(messages.data ?? []).map((m) => (
                <div
                  key={m.id}
                  className={`rounded-md border p-3 text-sm ${
                    m.role === "user"
                      ? "border-slate-200 bg-slate-50 text-slate-700"
                      : "border-slate-200 bg-white text-slate-800"
                  }`}
                >
                  <Markdown>{m.content}</Markdown>
                  {m.role === "assistant" && m.output_tokens !== null && (
                    <p className="mt-2 border-t border-slate-100 pt-1 text-[11px] text-slate-400">
                      {(
                        (m.input_tokens ?? 0) +
                        (m.cache_read_tokens ?? 0) +
                        (m.cache_creation_tokens ?? 0)
                      ).toLocaleString()}{" "}
                      in · {m.output_tokens.toLocaleString()} out
                      {m.cache_read_tokens
                        ? ` · ${m.cache_read_tokens.toLocaleString()} of that cached`
                        : ""}
                    </p>
                  )}
                </div>
              ))}

              {stream.pending && (
                <div className="rounded-md border border-slate-200 bg-white p-3 text-sm text-slate-800">
                  <Markdown>{stream.pending}</Markdown>
                  <span className="ml-0.5 inline-block h-4 w-2 animate-pulse bg-slate-400 align-middle" />
                </div>
              )}
            </div>

            {stream.error && (
              <p className="rounded border border-rose-300 bg-rose-50 p-2 text-xs text-rose-800">
                {stream.error}
              </p>
            )}

            {/* Per question, not per thread. Phase C measured the trade:
                retrieval halves time-to-first-token and costs MORE, because a
                per-question context forfeits the cached prefix. Which side of
                that matters depends on what is being asked. */}
            <label className="flex items-center gap-2 text-xs text-slate-500">
              <input
                type="checkbox"
                checked={useRetrieval}
                onChange={(e) => setUseRetrieval(e.target.checked)}
              />
              Search excerpts instead of reading everything (faster to start, no
              cached prefix)
            </label>

            <div className="flex gap-2">
              <input
                value={draft}
                onChange={(e) => setDraft(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !e.shiftKey) {
                    e.preventDefault();
                    send();
                  }
                }}
                placeholder="Ask something…"
                className="flex-1 rounded border border-slate-300 px-3 py-2 text-sm"
              />
              <button
                type="button"
                onClick={send}
                disabled={stream.status === "streaming" || !draft.trim()}
                className="rounded bg-slate-800 px-3 py-2 text-sm font-medium text-white disabled:bg-slate-300"
              >
                Ask
              </button>
            </div>
          </div>
        )}
      </section>
    </div>
  );
}
