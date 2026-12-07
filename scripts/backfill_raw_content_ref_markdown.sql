-- Run in one session. For a preview, run through the two preview SELECTs, then ROLLBACK.
BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ;

CREATE TEMP VIEW vbpl_markdown_backfill AS
SELECT s.id, s.source_record_id, s.raw_content_ref AS old_ref, md.ref, md.sha,
       CASE
           WHEN md.entries = 0 THEN 'no normalized Markdown'
           WHEN md.entries > 1 THEN 'conflicting normalized Markdown entries'
           WHEN md.sha IS NULL OR md.sha !~ '^[0-9a-f]{64}$' THEN 'invalid or missing SHA-256'
           WHEN md.ref IS NULL OR md.ref NOT LIKE '%.md' THEN 'invalid Markdown ref'
           WHEN obj.id IS NULL THEN 'object not found in Storage'
           WHEN obj.name <> 'vbpl/' || s.source_record_id || '/' || md.sha || '/origin.md'
               THEN 'object key does not match document and SHA-256'
       END AS skip_reason
FROM public.source_documents s
CROSS JOIN LATERAL (
    SELECT count(*) AS entries, min(ref) AS ref, min(sha) AS sha
    FROM (
        SELECT DISTINCT f->>'storage_ref' AS ref, f->>'sha256' AS sha
        FROM jsonb_array_elements(CASE WHEN jsonb_typeof(s.raw_metadata->'stored_files') = 'array'
             THEN s.raw_metadata->'stored_files' ELSE '[]'::jsonb END) f
        WHERE f->>'role' = 'normalized_markdown'
    ) AS targets
) md
LEFT JOIN storage.objects obj ON obj.bucket_id = split_part(md.ref, '/', 1)
    AND obj.name = substr(md.ref, strpos(md.ref, '/') + 1)
WHERE s.source_id = 'vbpl'
  AND (s.raw_content_ref IS NULL OR s.raw_content_ref ~* '[.]html?$');

SELECT count(*) AS candidates, count(*) FILTER (WHERE skip_reason IS NULL) AS ready
FROM vbpl_markdown_backfill;
SELECT source_record_id, old_ref, skip_reason
FROM vbpl_markdown_backfill WHERE skip_reason IS NOT NULL ORDER BY source_record_id;

UPDATE public.source_documents s
SET raw_content_ref = b.ref, raw_content_sha256 = b.sha, updated_at = now()
FROM vbpl_markdown_backfill b
WHERE s.id = b.id AND b.skip_reason IS NULL;

SELECT count(*) AS total, count(*) FILTER (WHERE raw_content_ref LIKE '%.md') AS markdown_refs,
       count(*) FILTER (WHERE raw_content_ref ~* '[.]html?$') AS html_refs,
       count(*) FILTER (WHERE raw_content_ref IS NULL) AS null_refs
FROM public.source_documents WHERE source_id = 'vbpl';

DROP VIEW pg_temp.vbpl_markdown_backfill;
COMMIT;
