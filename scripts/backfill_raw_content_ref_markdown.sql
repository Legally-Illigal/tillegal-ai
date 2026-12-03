-- Backfill: point raw_content_ref / raw_content_sha256 to the parsed normalized Markdown
-- (stored_files[] item with role = 'normalized_markdown') instead of the pre-parser raw HTML.
--
-- Rows WITHOUT a normalized_markdown entry (e.g. markdown_skipped_reason = 'antiword_unavailable')
-- are intentionally left untouched and keep their previous ref as fallback.
--
-- Run a PREVIEW first, then the UPDATE.

-- ============ 1. PREVIEW: rows that will be updated ============
SELECT s.id,
       s.title,
       s.raw_content_ref                                                        AS current_ref,
       f->>'storage_ref'                                                        AS new_ref,
       (f->>'storage_ref') LIKE '%.md'                                          AS new_ref_is_md,
       s.raw_metadata->>'markdown_skipped_reason'                               AS skipped_reason
FROM public.source_documents s
CROSS JOIN LATERAL (
    SELECT elem AS f
    FROM jsonb_array_elements(s.raw_metadata->'stored_files') elem
    WHERE elem->>'role' = 'normalized_markdown'
      AND coalesce(elem->>'storage_ref', '') <> ''
    LIMIT 1
) md
WHERE f->>'storage_ref' IS DISTINCT FROM s.raw_content_ref;

-- ============ 2. Counts by target state ============
SELECT count(*) FILTER (WHERE raw_content_ref LIKE '%.md')    AS already_md,
       count(*) FILTER (WHERE raw_content_ref LIKE '%.html'
                          OR raw_content_ref LIKE '%.htm')     AS still_html,
       count(*) FILTER (WHERE raw_content_ref IS NULL)          AS null_ref,
       count(*)                                                 AS total
FROM public.source_documents;

-- ============ 3. UPDATE ============
UPDATE public.source_documents s
SET raw_content_ref    = f->>'storage_ref',
    raw_content_sha256 = f->>'sha256',
    updated_at         = now()
FROM LATERAL (
    SELECT elem AS f
    FROM jsonb_array_elements(s.raw_metadata->'stored_files') elem
    WHERE elem->>'role' = 'normalized_markdown'
      AND coalesce(elem->>'storage_ref', '') <> ''
    LIMIT 1
) md
WHERE f->>'storage_ref' IS DISTINCT FROM s.raw_content_ref;

-- ============ 4. VERIFY after update ============
SELECT count(*) FILTER (WHERE raw_content_ref LIKE '%.md')    AS md_ref,
       count(*) FILTER (WHERE raw_content_ref LIKE '%.html'
                          OR raw_content_ref LIKE '%.htm')     AS still_html,
       count(*) FILTER (WHERE raw_content_ref IS NULL)          AS null_ref,
       count(*)                                                 AS total
FROM public.source_documents;

-- still_html > 0 sau update => các row đó KHÔNG có normalized_markdown trong stored_files.
-- Kiểm tra nguyên nhân:
--   SELECT id, raw_metadata->>'markdown_skipped_reason' AS reason, count(*)
--   FROM public.source_documents
--   WHERE raw_content_ref LIKE '%.html' OR raw_content_ref LIKE '%.htm'
--   GROUP BY 2;
