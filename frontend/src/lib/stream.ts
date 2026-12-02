// Server-Sent Events, read by hand.  Design: requirements/007_phase_c_plan.md Commit 2.
//
// WHY NOT `EventSource`. The browser ships an SSE client and it looks like
// exactly the right tool. It is GET-only: it cannot send a request body and
// cannot set headers. Our requests are POSTs carrying an id and (later) a
// conversation, so the built-in is unusable and we read the response body
// ourselves. That is the ~40 lines below.
//
// The alternative is a dependency (`@microsoft/fetch-event-source`) which
// exists *because* EventSource is GET-only. Not taken: the parsing is 40 lines
// with no edge we don't understand, and a dependency adopted before feeling the
// problem it solves is one we can't evaluate. Revisit if
// reconnect-with-resume is ever wanted — that is what the library actually buys
// and it is genuinely fiddly.
//
// THE PART THAT BITES: a network chunk has no relationship to a frame boundary.
// One `read()` can deliver half a frame, or three and a half. `buffer` below is
// what holds a trailing partial frame back until the rest arrives. Get this
// wrong and you have a bug that never appears in local development, where
// responses arrive fast enough to look atomic, and appears immediately on a
// slow connection.

export interface SseFrame {
  event: string;
  data: unknown;
}

/** Parse one `event: x\ndata: {...}` block. Unnamed events default to "message",
 *  per the SSE spec. */
function parseFrame(raw: string): SseFrame | null {
  let event = "message";
  const dataLines: string[] = [];
  for (const line of raw.split("\n")) {
    if (line.startsWith("event:")) event = line.slice(6).trim();
    else if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
    // Anything else (`:` comments, `id:`, `retry:`) is ignored on purpose.
  }
  if (dataLines.length === 0) return null;
  try {
    return { event, data: JSON.parse(dataLines.join("\n")) };
  } catch {
    return { event, data: dataLines.join("\n") };
  }
}

/**
 * POST to `url` and yield each SSE frame as it arrives.
 *
 * An async generator rather than a callback API so the caller writes an
 * ordinary `for await` loop and gets `break`, `try/finally` and early return
 * for free.
 */
export async function* postSse(
  url: string,
  body?: unknown,
  signal?: AbortSignal,
): AsyncGenerator<SseFrame> {
  const res = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
    signal,
  });

  // A non-2xx here is an honest status code — the failure happened before the
  // stream opened. Once it is open, failures arrive as `error` frames instead;
  // see the route's module docstring.
  if (!res.ok || !res.body) {
    const detail = await res.text().catch(() => "");
    throw new Error(`${res.status} ${res.statusText}${detail ? `: ${detail}` : ""}`);
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      // `stream: true` keeps a multi-byte character split across two chunks
      // from being decoded as garbage.
      buffer += decoder.decode(value, { stream: true });

      const frames = buffer.split("\n\n");
      buffer = frames.pop() ?? ""; // the trailing partial — hold it back
      for (const frame of frames) {
        const parsed = parseFrame(frame);
        if (parsed) yield parsed;
      }
    }
    // Whatever is left after the body ends, if the server did not terminate the
    // last frame with a blank line.
    const parsed = buffer.trim() ? parseFrame(buffer) : null;
    if (parsed) yield parsed;
  } finally {
    reader.releaseLock();
  }
}

/** `done` frame payload — what the call actually cost. */
export interface StreamUsage {
  model: string;
  input_tokens: number | null;
  output_tokens: number | null;
  cache_read_input_tokens: number | null;
  cache_creation_input_tokens: number | null;
}

/** `start` frame payload — what went into the context. */
export interface StreamStart {
  /** The `briefs` row this stream is being recorded into. */
  brief_id: number;
  notes: number;
  profile_documents: number;
  dropped_transcripts: number[];
  estimated_tokens: number;
}
