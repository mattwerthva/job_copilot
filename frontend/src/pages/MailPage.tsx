// Mail — Gmail sync status and the triage list (ingest I3b,
// `requirements/016_email_calendar_plan.md` D3).
//
// Most synced mail never appears here: the rules attach it to an opportunity
// and it shows on that opportunity's timeline. This page is for what they
// could not place. Every action invalidates the triage list rather than
// editing it in the cache, because one action can remove several rows (an
// attach moves the thread, an ignore erases every waiting message from the
// address) and the server is the one that knows which.

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ApiError,
  assignEmail,
  ignoreSender,
  listOpportunities,
  listTriage,
  markEmailPersonal,
  queryKeys,
  type Email,
  type EmailAssign,
} from "../lib/api";
import { ALL_OPPORTUNITIES, assignNotice } from "../lib/mail";
import GmailSyncBar from "../components/GmailSyncBar";
import TriageList from "../components/TriageList";

function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.detail;
  return error instanceof Error ? error.message : "Something went wrong.";
}

export default function MailPage() {
  const queryClient = useQueryClient();
  // The outcome of the LAST action, whichever it was. Held here rather than
  // read from each mutation's `error`, which would keep showing an old failure
  // after a different action succeeded.
  const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null);
  const onError = (error: unknown) =>
    setNotice({ ok: false, text: `That didn't work: ${errorMessage(error)}` });

  const triageQuery = useQuery({ queryKey: queryKeys.triage, queryFn: listTriage });
  const opportunitiesQuery = useQuery({
    queryKey: queryKeys.opportunities(ALL_OPPORTUNITIES),
    queryFn: () => listOpportunities(ALL_OPPORTUNITIES),
  });

  /** What changed for the triage count, the nav badge, and (on attach) a timeline. */
  function refresh(opportunityId?: number) {
    queryClient.invalidateQueries({ queryKey: queryKeys.triage });
    queryClient.invalidateQueries({ queryKey: queryKeys.gmailSync });
    if (opportunityId !== undefined) {
      queryClient.invalidateQueries({ queryKey: queryKeys.opportunity(opportunityId) });
    }
  }

  const assignMutation = useMutation({
    mutationFn: ({ email, body }: { email: Email; body: EmailAssign }) =>
      assignEmail(email.id, body),
    onSuccess: (result) => {
      setNotice({ ok: true, text: assignNotice(result) });
      refresh(result.email.opportunity_id ?? undefined);
      if (result.created_opportunity) {
        queryClient.invalidateQueries({ queryKey: ["opportunities"] });
        queryClient.invalidateQueries({ queryKey: queryKeys.funnel });
        queryClient.invalidateQueries({ queryKey: queryKeys.contacts });
      }
    },
    onError,
  });

  const personalMutation = useMutation({
    mutationFn: (email: Email) => markEmailPersonal(email.id),
    onSuccess: () => {
      setNotice({ ok: true, text: "Marked personal." });
      refresh();
    },
    onError,
  });

  const ignoreMutation = useMutation({
    mutationFn: ignoreSender,
    onSuccess: (result) => {
      setNotice({
        ok: true,
        text:
          `Ignoring ${result.address}` +
          (result.tombstoned > 0 ? ` — ${result.tombstoned} waiting message(s) erased.` : "."),
      });
      refresh();
    },
    onError,
  });

  const emails = triageQuery.data ?? [];

  return (
    <section className="flex flex-col gap-4">
      <div>
        <h1 className="text-xl font-semibold">Mail</h1>
        <p className="mt-1 text-sm text-slate-500">
          Job mail the rules could not place. Attach it, or say it isn't job mail. Everything they
          could place is already on its opportunity.
        </p>
      </div>

      <GmailSyncBar />

      {notice && (
        <p
          className={`rounded-md px-3 py-2 text-sm ${
            notice.ok ? "bg-emerald-50 text-emerald-800" : "bg-red-50 text-red-700"
          }`}
        >
          {notice.text}
        </p>
      )}

      <div className="flex items-center justify-between">
        <h2 className="text-sm font-semibold uppercase tracking-wide text-slate-500">
          Triage{triageQuery.data ? ` — ${emails.length}` : ""}
        </h2>
      </div>

      {triageQuery.isLoading && <p className="text-sm text-slate-500">Loading…</p>}
      {triageQuery.isError && (
        <p className="rounded-md bg-red-50 px-3 py-2 text-sm text-red-700">
          Couldn't load triage: {errorMessage(triageQuery.error)}
        </p>
      )}
      {triageQuery.data && (
        <TriageList
          emails={emails}
          opportunities={opportunitiesQuery.data ?? []}
          onAssign={(email, body) => assignMutation.mutate({ email, body })}
          onPersonal={(email) => personalMutation.mutate(email)}
          onIgnoreSender={(address) => ignoreMutation.mutate(address)}
          pendingId={
            assignMutation.isPending
              ? assignMutation.variables.email.id
              : personalMutation.isPending
                ? personalMutation.variables.id
                : null
          }
          pendingSender={ignoreMutation.isPending ? ignoreMutation.variables : null}
        />
      )}
    </section>
  );
}
