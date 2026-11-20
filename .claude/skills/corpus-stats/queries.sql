-- Corpus stats for job_copilot. Read-only; safe against the live dev database.
--
-- Run:  docker exec -i job_copilot_pg psql -U dev -d job_copilot \
--           -v floor=500 -f - < queries.sql
--
-- `floor` is MIN_TRANSCRIPT_CHARS from backend/app/services/chunking.py. Pass
-- the real value; a stale default turns the reconciliation below into a lie.

\pset footer off
\timing off

\echo '## 1. Every table, exact row counts'
-- Dynamic on purpose: an explicit UNION list of tables goes stale the moment a
-- migration adds one, and goes stale silently. query_to_xml runs a real
-- count(*) per table, so this is exact, not reltuples' estimate.
SELECT c.relname AS "table",
       (xpath('/row/cnt/text()',
              query_to_xml(format('SELECT count(*) AS cnt FROM %I.%I',
                                  n.nspname, c.relname),
                           false, true, '')))[1]::text::bigint AS rows
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public' AND c.relkind = 'r' AND c.relname <> 'alembic_version'
ORDER BY 2 DESC;

\echo ''
\echo '## 2. Opportunities by status'
SELECT status, count(*) FROM opportunities GROUP BY 1 ORDER BY 2 DESC;

\echo ''
\echo '## 3. Notes — source, kind, pipeline coverage'
SELECT source, kind, count(*) AS notes,
       count(transcript)     AS with_transcript,
       count(extracted_at)   AS extracted,
       count(embedded_at)    AS embedded,
       count(opportunity_id) AS linked
FROM notes GROUP BY 1, 2 ORDER BY 3 DESC;

SELECT min(occurred_at)::date AS earliest,
       max(occurred_at)::date AS latest,
       count(DISTINCT external_folder_name) AS granola_folders,
       count(*) FILTER (WHERE opportunity_id IS NULL) AS unlinked_inbox
FROM notes;

\echo ''
\echo '## 4. Chunks and vectors'
SELECT count(*) AS chunks,
       count(embedding) AS embedded,
       count(*) - count(embedding) AS missing_vector,
       count(DISTINCT note_id) AS notes_chunked,
       round(avg(length(content))) AS avg_chars,
       max(length(content)) AS max_chars,
       pg_size_pretty(sum(length(content))::bigint) AS indexed_text
FROM chunks;

-- More than one row here is embedding drift: a mixed index cannot be compared
-- against an earlier recall measurement.
SELECT embedding_model, embedding_version, count(*)
FROM chunks GROUP BY 1, 2 ORDER BY 3 DESC;

\echo ''
\echo '## 5. Reconciliation — notes embedded but never chunked'
-- Expected, not a defect: transcripts under MIN_TRANSCRIPT_CHARS are skipped
-- (test recordings, abandoned calls). `above_floor` is the number that is NOT
-- explained by that rule, and is the only figure here worth investigating.
SELECT count(*) AS embedded_no_chunks,
       count(*) FILTER (WHERE length(transcript) >= :floor) AS above_floor,
       round(avg(length(transcript))) AS avg_chars,
       max(length(transcript)) AS max_chars
FROM notes n
WHERE n.embedded_at IS NOT NULL
  AND NOT EXISTS (SELECT 1 FROM chunks c WHERE c.note_id = n.id);

\echo '   ids above the floor (investigate these):'
SELECT n.id, n.occurred_at::date, length(n.transcript) AS chars, n.embedding_version
FROM notes n
WHERE n.embedded_at IS NOT NULL
  AND length(n.transcript) >= :floor
  AND NOT EXISTS (SELECT 1 FROM chunks c WHERE c.note_id = n.id)
ORDER BY 3 DESC;

\echo ''
\echo '## 6. Emails — direction, triage, and body debt'
-- Direction mirrors services/ledger.py: an email is OUTBOUND iff its Gmail
-- labels contain SENT; notes are always inbound. This is a copy of that
-- expression, so if ledger.py's definition changes this must change with it --
-- the whole ledger (days_quiet, ball_in_court) rests on it.
SELECT CASE WHEN 'SENT' = ANY(labels) THEN 'outbound (owner sent)' ELSE 'inbound' END AS direction,
       count(*) AS emails,
       count(opportunity_id) AS linked,
       count(body) AS with_body
FROM emails WHERE source = 'gmail' GROUP BY 1 ORDER BY 2 DESC;

\echo '   triage lifecycle, with body coverage:'
-- Body coverage is only meaningful per triage status. gmail_sync.BODY_OWED is
-- `triage_status IN ('matched','assigned') AND body_fetched_at IS NULL`, so a
-- filtered or personal email having no body is the rule working, not a debt.
-- Reporting one "header-only" total invites exactly that misreading.
SELECT triage_status,
       count(*) AS emails,
       count(body) AS with_body,
       count(*) - count(body) AS no_body,
       count(body_fetched_at) AS fetch_attempted
FROM emails GROUP BY 1 ORDER BY 4 DESC;

\echo '   the real body debt (the BODY_OWED set):'
SELECT count(*) AS bodies_owed
FROM emails e
WHERE e.source = 'gmail'
  AND e.triage_status IN ('matched', 'assigned')
  AND e.body_fetched_at IS NULL;

\echo '   how routed mail was matched (NULL = never routed):'
SELECT coalesce(match_method, '(unrouted/filtered)') AS match_method, count(*)
FROM emails GROUP BY 1 ORDER BY 2 DESC;

SELECT source, count(*) AS emails,
       min(occurred_at)::date AS earliest, max(occurred_at)::date AS latest
FROM emails GROUP BY 1 ORDER BY 2 DESC;

\echo '## 7. LLM output — proposals, briefs, chat, agent'
SELECT status, count(*) FROM field_proposals GROUP BY 1 ORDER BY 2 DESC;

\echo ''
\echo '## 8. Worker queue'
SELECT kind, status, count(*) FROM tasks GROUP BY 1, 2 ORDER BY 1, 3 DESC;

\echo '   failure causes (first line of each distinct error):'
SELECT kind, split_part(last_error, ':', 1) AS cause, count(*)
FROM tasks WHERE status = 'failed'
GROUP BY 1, 2 ORDER BY 3 DESC;

\echo ''
\echo '## 9. Volume on disk and in text'
SELECT pg_size_pretty(pg_database_size(current_database())) AS db_size,
       (SELECT pg_size_pretty(sum(coalesce(length(transcript), 0))::bigint) FROM notes)  AS transcripts,
       (SELECT pg_size_pretty(sum(coalesce(length(body), 0))::bigint) FROM notes)        AS note_bodies,
       (SELECT pg_size_pretty(sum(coalesce(length(body), 0))::bigint) FROM emails)       AS email_bodies,
       (SELECT pg_size_pretty(sum(coalesce(length(jd_text), 0))::bigint) FROM opportunities) AS jd_text;
