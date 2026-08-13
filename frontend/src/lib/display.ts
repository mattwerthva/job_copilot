// Shared display formatting. Not part of the frozen API contract — these are
// presentation helpers, so keep them out of api.ts.

/**
 * The opportunity's display label: `"{company} - {primary POC}"`.
 *
 * The POC is the stable anchor early on (PRD Amendment A): `company` is often a
 * placeholder like "TBD" when a recruiter first pings, so the label carries the
 * name that actually identifies the row. Falls back to the company alone when
 * there is no primary contact.
 *
 * Structurally typed on purpose — every caller passes something that extends
 * `Opportunity` plus `primary_contact` (grid rows, the detail payload).
 */
export function opportunitySlug(opportunity: {
  company: string;
  primary_contact: { name: string } | null;
}): string {
  const poc = opportunity.primary_contact?.name?.trim();
  return poc ? `${opportunity.company} - ${poc}` : opportunity.company;
}
