CREATE TABLE public.source_document_quarantine (
    source_id text NOT NULL,
    source_record_id text NOT NULL,
    reason text NOT NULL CHECK (btrim(reason) <> ''),
    quarantined_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (source_id, source_record_id)
);

ALTER TABLE public.source_document_quarantine ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.source_document_quarantine FROM PUBLIC, anon, authenticated, service_role;
GRANT SELECT ON public.source_document_quarantine TO service_role;

INSERT INTO public.source_document_quarantine (source_id, source_record_id, reason)
VALUES ('vbpl', '40321', 'Metadata identifies 4101/2005/QĐ-UBND but the full text is 4302/2008/QĐ-UBND.');

CREATE OR REPLACE VIEW public.resolved_source_documents WITH (security_invoker = true) AS
SELECT s.id, s.source_id, s.source_record_id, s.source_snapshot_id, s.canonical_document_id,
    CASE WHEN 'title' = ANY(c.disputed_fields) THEN s.title ELSE coalesce(c.title, s.title) END AS title,
    CASE WHEN 'document_number' = ANY(c.disputed_fields) THEN NULL ELSE coalesce(c.document_number, s.document_number) END AS document_number,
    CASE WHEN 'document_type' = ANY(c.disputed_fields) THEN NULL ELSE coalesce(c.document_type, s.document_type) END AS document_type,
    CASE WHEN 'issuing_authority' = ANY(c.disputed_fields) THEN NULL ELSE coalesce(c.issuing_authority, s.issuing_authority) END AS issuing_authority,
    CASE WHEN 'issued_on' = ANY(c.disputed_fields) THEN NULL ELSE coalesce(c.issued_on, s.issued_on) END AS issued_on,
    CASE WHEN 'effective_from' = ANY(c.disputed_fields) THEN NULL ELSE coalesce(c.effective_from, s.effective_from) END AS effective_from,
    CASE WHEN 'effective_to' = ANY(c.disputed_fields) THEN NULL ELSE coalesce(c.effective_to, s.effective_to) END AS effective_to,
    s.language, s.source_url, s.usage_policy,
    CASE WHEN c.disputed_fields && ARRAY['effective_from','effective_to']
              OR c.effective_to IS DISTINCT FROM s.effective_to AND c.effective_to IS NOT NULL
         THEN NULL ELSE s.effect_status_reported END AS effect_status_reported,
    s.raw_content_format, s.raw_content, s.raw_file_ref, s.raw_content_ref, s.raw_file_sha256, s.raw_content_sha256,
    CASE WHEN c.id IS NULL THEN s.raw_metadata ELSE s.raw_metadata || jsonb_build_object(
         'canonical_document_id', c.id, 'field_sources', c.field_sources, 'disputed_fields', c.disputed_fields)
    END AS raw_metadata,
    s.collected_at, s.created_at, s.updated_at
FROM public.source_documents s LEFT JOIN public.canonical_documents c ON c.id = s.canonical_document_id
WHERE NOT EXISTS (
    SELECT 1 FROM public.source_document_quarantine q
    WHERE q.source_id = s.source_id AND q.source_record_id = s.source_record_id
);
