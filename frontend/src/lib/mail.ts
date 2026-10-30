// Shared by the Mail page and the opportunity timeline (ingest I3c).
// Presentation helpers, not contract: kept out of api.ts like display.ts.

import type { EmailAssignResult } from "./api";

/** Every opportunity, closed ones included: mail keeps arriving about a role
 * after it ends ("not selected" is when the feedback email comes). */
export const ALL_OPPORTUNITIES = { include_reference: true, include_terminal: true } as const;

/** What an assign did, in one line. */
export function assignNotice(result: EmailAssignResult): string {
  const parts = [result.created_opportunity ? "Created and attached" : "Attached"];
  if (result.thread_moved > 0) parts.push(`${result.thread_moved} more from the thread followed`);
  if (result.contacts_learned > 0) parts.push("saved the sender's address on the contact");
  return parts.join("; ") + ".";
}
