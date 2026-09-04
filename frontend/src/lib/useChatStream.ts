// Chat streaming — the same hook shape as the brief (Phase C, Commit 3).
//
// Reuses `postSse` unchanged. The only differences from `useBriefStream` are
// that the answer is appended to a message list rather than replacing a single
// block, and that the completed turn is persisted server-side — so on reload
// the conversation comes back from the database, not from this state.

import { useCallback, useRef, useState } from "react";

import { postSse, type StreamUsage } from "./stream";

export type ChatStatus = "idle" | "streaming" | "error";

export interface ChatStream {
  status: ChatStatus;
  /** The in-flight answer. Empty once the turn completes and the persisted
   *  message list takes over. */
  pending: string;
  error: string | null;
  missingScopeIds: number[];
  usage: StreamUsage | null;
  ask: (threadId: number, question: string, retrieve?: boolean) => Promise<void>;
  cancel: () => void;
}

export function useChatStream(onComplete: () => void): ChatStream {
  const [status, setStatus] = useState<ChatStatus>("idle");
  const [pending, setPending] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [missingScopeIds, setMissingScopeIds] = useState<number[]>([]);
  const [usage, setUsage] = useState<StreamUsage | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  const cancel = useCallback(() => {
    abortRef.current?.abort();
    abortRef.current = null;
  }, []);

  const ask = useCallback(
    async (threadId: number, question: string, retrieve = false) => {
      cancel();
      const controller = new AbortController();
      abortRef.current = controller;

      setStatus("streaming");
      setPending("");
      setError(null);
      setUsage(null);

      // Same rule as the brief: the 200 was committed before the answer was, so
      // "the stream ended" and "the answer finished" are different facts.
      let sawDone = false;

      try {
        for await (const frame of postSse(
          `/api/chat/threads/${threadId}/messages`,
          { question, retrieve },
          controller.signal,
        )) {
          if (frame.event === "token") {
            const { text } = frame.data as { text: string };
            setPending((prior) => prior + text);
          } else if (frame.event === "start") {
            const { missing_scope_ids } = frame.data as { missing_scope_ids: number[] };
            setMissingScopeIds(missing_scope_ids ?? []);
          } else if (frame.event === "done") {
            sawDone = true;
            setUsage(frame.data as StreamUsage);
          } else if (frame.event === "error") {
            const { message } = frame.data as { message: string };
            setError(message);
            setStatus("error");
            return;
          }
        }
        if (!sawDone) {
          setError("the stream ended before the answer was complete");
          setStatus("error");
          return;
        }
        setStatus("idle");
        setPending("");
        onComplete(); // refetch the persisted thread — the DB is the record
      } catch (err) {
        if (controller.signal.aborted) {
          setStatus("idle");
          return;
        }
        setError(err instanceof Error ? err.message : String(err));
        setStatus("error");
      } finally {
        abortRef.current = null;
      }
    },
    [cancel, onComplete],
  );

  return { status, pending, error, missingScopeIds, usage, ask, cancel };
}
