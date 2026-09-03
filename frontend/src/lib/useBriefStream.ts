// The brief stream, as React state.  OWNER: Phase C, Commit 2.
//
// WHY NOT TanStack Query — for the stream only.
//
// TanStack Query's model is request -> one final value, cached under a key. A
// stream has no single value until it ends, and the thing we want to render is
// the *partial* value, changing many times a second. Fighting that (calling
// `setQueryData` per token) turns the query cache into a re-render bus and gets
// slower as the answer grows.
//
// So the split is explicit, and it is a split rather than a replacement:
//
//   * TanStack Query keeps everything it already owns — the opportunity, its
//     notes, its proposals, the timeline. Nothing about those changes.
//   * The streamed text lives in local `useState`, appended per token frame.
//
// This is the frontend decision most likely to be got wrong by reaching for the
// tool already in the project, which is why it is written down rather than left
// to taste.

import { useCallback, useRef, useState } from "react";

import { postSse, type StreamStart, type StreamUsage } from "./stream";

export type BriefStatus = "idle" | "streaming" | "done" | "error";

export interface BriefStream {
  status: BriefStatus;
  text: string;
  start: StreamStart | null;
  usage: StreamUsage | null;
  error: string | null;
  run: () => Promise<void>;
  cancel: () => void;
}

export function useBriefStream(opportunityId: number): BriefStream {
  const [status, setStatus] = useState<BriefStatus>("idle");
  const [text, setText] = useState("");
  const [start, setStart] = useState<StreamStart | null>(null);
  const [usage, setUsage] = useState<StreamUsage | null>(null);
  const [error, setError] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  const cancel = useCallback(() => {
    abortRef.current?.abort();
    abortRef.current = null;
  }, []);

  const run = useCallback(async () => {
    cancel();
    const controller = new AbortController();
    abortRef.current = controller;

    setStatus("streaming");
    setText("");
    setStart(null);
    setUsage(null);
    setError(null);

    // A stream that ends without a `done` frame is a failure BY CONSTRUCTION —
    // the status line was committed as 200 long before the answer was, so
    // "ended" and "succeeded" are different facts and this flag is what keeps
    // them apart.
    let sawDone = false;

    try {
      for await (const frame of postSse(
        `/api/opportunities/${opportunityId}/brief`,
        undefined,
        controller.signal,
      )) {
        if (frame.event === "token") {
          const { text: chunk } = frame.data as { text: string };
          setText((prior) => prior + chunk);
        } else if (frame.event === "start") {
          setStart(frame.data as StreamStart);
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
      setStatus("done");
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
  }, [opportunityId, cancel]);

  return { status, text, start, usage, error, run, cancel };
}
