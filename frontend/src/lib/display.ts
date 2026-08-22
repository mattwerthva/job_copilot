// Shared display formatting. Not part of the frozen API contract — these are
// presentation helpers, so keep them out of api.ts.

/** What an unknown employer looks like on screen.
 *
 * This constant is the ONLY place "TBD" exists in the system. The database
 * stores absence as `company_id IS NULL` (migration 0005) precisely so that no
 * magic string sits in a column waiting for a future reader to special-case it.
 * Rendering it is a presentation decision, and it lives here. */
export const UNKNOWN_COMPANY_LABEL = "TBD";

/**
 * The opportunity's display label: `"{company} - {primary POC}"`.
 *
 * The POC is the stable anchor early on (PRD Amendment A): the employer is often
 * unknown when a recruiter first pings, so the label carries the name that
 * actually identifies the row. An unknown employer renders as "TBD", and with no
 * POC either the label is just "TBD" — which is honest, and the row is then
 * worth enriching.
 *
 * Structurally typed on purpose — every caller passes something that extends
 * `Opportunity` plus `primary_contact` (grid rows, the detail payload).
 */
export function opportunitySlug(opportunity: {
  company: { name: string } | null;
  primary_contact: { name: string } | null;
}): string {
  const company = opportunity.company?.name?.trim() || UNKNOWN_COMPANY_LABEL;
  const poc = opportunity.primary_contact?.name?.trim();
  return poc ? `${company} - ${poc}` : company;
}
