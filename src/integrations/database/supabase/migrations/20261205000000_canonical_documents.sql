-- Only manually confirmed groups are linked. Source observations remain untouched.
CREATE TABLE public.canonical_documents (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    title text,
    document_number text,
    document_type text,
    issuing_authority text,
    issued_on date,
    effective_from date,
    effective_to date,
    -- A reference per verified value; disputed fields have no canonical value.
    field_sources jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(field_sources) = 'object'),
    disputed_fields text[] NOT NULL DEFAULT '{}',
    CHECK (effective_from <= effective_to),
    CHECK (disputed_fields <@ ARRAY['title', 'document_number', 'document_type', 'issuing_authority', 'issued_on', 'effective_from', 'effective_to']::text[]),
    CHECK (title IS NULL OR (NOT ('title' = ANY(disputed_fields)) AND nullif(trim(field_sources->>'title'), '') IS NOT NULL)),
    CHECK (document_number IS NULL OR (NOT ('document_number' = ANY(disputed_fields)) AND nullif(trim(field_sources->>'document_number'), '') IS NOT NULL)),
    CHECK (document_type IS NULL OR (NOT ('document_type' = ANY(disputed_fields)) AND nullif(trim(field_sources->>'document_type'), '') IS NOT NULL)),
    CHECK (issuing_authority IS NULL OR (NOT ('issuing_authority' = ANY(disputed_fields)) AND nullif(trim(field_sources->>'issuing_authority'), '') IS NOT NULL)),
    CHECK (issued_on IS NULL OR (NOT ('issued_on' = ANY(disputed_fields)) AND nullif(trim(field_sources->>'issued_on'), '') IS NOT NULL)),
    CHECK (effective_from IS NULL OR (NOT ('effective_from' = ANY(disputed_fields)) AND nullif(trim(field_sources->>'effective_from'), '') IS NOT NULL)),
    CHECK (effective_to IS NULL OR (NOT ('effective_to' = ANY(disputed_fields)) AND nullif(trim(field_sources->>'effective_to'), '') IS NOT NULL))
);
ALTER TABLE public.canonical_documents ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.canonical_documents FROM PUBLIC, anon, authenticated;
GRANT SELECT ON public.canonical_documents TO service_role;
ALTER TABLE public.source_documents ADD COLUMN canonical_document_id uuid REFERENCES public.canonical_documents(id);
CREATE INDEX source_documents_canonical_idx ON public.source_documents(canonical_document_id)
    WHERE canonical_document_id IS NOT NULL;

CREATE VIEW public.resolved_source_documents WITH (security_invoker = true) AS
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
FROM public.source_documents s LEFT JOIN public.canonical_documents c ON c.id = s.canonical_document_id;
REVOKE ALL ON public.resolved_source_documents FROM PUBLIC, anon, authenticated;
GRANT SELECT ON public.resolved_source_documents TO service_role;

CREATE OR REPLACE FUNCTION public.get_source_document(p_source_document_id UUID)
RETURNS JSONB
LANGUAGE SQL
STABLE
SECURITY INVOKER
SET search_path = public, extensions
AS $$
    SELECT to_jsonb(document)
    FROM public.resolved_source_documents AS document
    WHERE document.id = p_source_document_id;
$$;

CREATE OR REPLACE FUNCTION public.search_sparse_legal_chunks(
    p_terms TEXT[],
    p_sparse_index_name TEXT,
    p_top_k INTEGER,
    p_as_of_date DATE,
    p_usage_policies TEXT[]
)
RETURNS TABLE (retrieval_chunk_id UUID, score DOUBLE PRECISION)
LANGUAGE SQL
STABLE
SECURITY INVOKER
SET search_path = public, extensions
SET statement_timeout = '30s'
AS $$
    WITH selected_index AS (
        SELECT sparse_index.*
        FROM public.sparse_indexes AS sparse_index
        WHERE sparse_index.index_name = p_sparse_index_name
            AND sparse_index.status = 'READY'
            AND sparse_index.document_count > 0
    ),
    query_terms AS (
        SELECT DISTINCT lower(query_term.value) AS term
        FROM unnest(p_terms) AS query_term(value)
        WHERE length(trim(query_term.value)) > 0
    ),
    -- Single pass over postings: one row per (document, term).
    doc_terms AS (
        SELECT
            posting.sparse_chunk_document_id,
            posting.term,
            sum(posting.term_frequency)::DOUBLE PRECISION AS term_frequency
        FROM public.sparse_postings AS posting
        JOIN selected_index ON selected_index.id = posting.sparse_index_id
        JOIN query_terms ON query_terms.term = posting.term
        GROUP BY posting.sparse_chunk_document_id, posting.term
    ),
    -- Every matched posting contributes exactly one doc_terms row per
    -- (document, term), so count(*) equals the previous count(DISTINCT ...).
    term_dfs AS (
        SELECT
            term,
            count(*)::DOUBLE PRECISION AS document_frequency
        FROM doc_terms
        GROUP BY term
    ),
    idf_weights AS (
        SELECT
            t.term,
            ln(
                1 + (
                    idx.document_count - t.document_frequency + 0.5
                ) / (t.document_frequency + 0.5)
            ) * (idx.k1 + 1) AS idf_k1,
            idx.k1,
            idx.b,
            idx.average_document_length
        FROM term_dfs t
        CROSS JOIN selected_index idx
    ),
    scored_candidates AS (
        SELECT
            p.sparse_chunk_document_id,
            sum(
                w.idf_k1 * p.term_frequency
                / (
                    p.term_frequency
                    + w.k1 * (
                        1 - w.b + w.b * d.token_count / GREATEST(w.average_document_length, 1)
                    )
                )
            )::DOUBLE PRECISION AS score
        FROM doc_terms p
        JOIN idf_weights w ON w.term = p.term
        JOIN public.sparse_chunk_documents d ON d.id = p.sparse_chunk_document_id
        WHERE d.status = 'INDEXED'
        GROUP BY p.sparse_chunk_document_id
        ORDER BY score DESC
        LIMIT GREATEST(LEAST(GREATEST(p_top_k, 1), 50) * 10, 100)
    )
    SELECT
        d.retrieval_chunk_id,
        s.score
    FROM scored_candidates s
    JOIN public.sparse_chunk_documents d ON d.id = s.sparse_chunk_document_id
    JOIN public.retrieval_chunks c ON c.id = d.retrieval_chunk_id
    JOIN public.resolved_source_documents src ON src.id = c.source_document_id
    WHERE src.usage_policy = ANY(p_usage_policies)
        AND (src.effective_from IS NULL OR src.effective_from <= p_as_of_date)
        AND (src.effective_to IS NULL OR src.effective_to >= p_as_of_date)
    ORDER BY s.score DESC, d.retrieval_chunk_id
    LIMIT LEAST(GREATEST(p_top_k, 1), 50);
$$;

CREATE OR REPLACE FUNCTION public.search_legal_chunks(
    p_query_embedding vector,
    p_dense_index_name TEXT,
    p_top_k INTEGER,
    p_as_of_date DATE,
    p_usage_policies TEXT[]
)
RETURNS TABLE (
    retrieval_chunk_id UUID,
    source_document_id UUID,
    document_structure_id UUID,
    dense_index_id UUID,
    chunk_key TEXT,
    content TEXT,
    similarity DOUBLE PRECISION,
    node_id TEXT,
    block_id TEXT,
    chunk_type TEXT,
    start_offset INTEGER,
    end_offset INTEGER,
    chunk_metadata JSONB,
    source_id TEXT,
    source_record_id TEXT,
    source_snapshot_id TEXT,
    title TEXT,
    language TEXT,
    source_url TEXT,
    issued_on DATE,
    effective_from DATE,
    effective_to DATE,
    effect_status_reported TEXT,
    usage_policy TEXT,
    source_metadata JSONB
)
LANGUAGE PLPGSQL
STABLE
SECURITY INVOKER
SET search_path = public, extensions
AS $$
BEGIN
    IF vector_dims(p_query_embedding) = 384 THEN
        RETURN QUERY
        SELECT
            chunk.id,
            document.id,
            chunk.document_structure_id,
            dense_index.id,
            chunk.chunk_key,
            chunk.content,
            1 - (embedding.embedding <=> p_query_embedding),
            chunk.node_id,
            chunk.block_id,
            chunk.chunk_type,
            chunk.start_offset,
            chunk.end_offset,
            chunk.metadata,
            document.source_id,
            document.source_record_id,
            document.source_snapshot_id,
            document.title,
            document.language,
            document.source_url,
            document.issued_on,
            document.effective_from,
            document.effective_to,
            document.effect_status_reported,
            document.usage_policy,
            document.raw_metadata
        FROM public.dense_chunk_embeddings AS embedding
        JOIN public.dense_indexes AS dense_index ON dense_index.id = embedding.dense_index_id
        JOIN public.retrieval_chunks AS chunk ON chunk.id = embedding.retrieval_chunk_id
        JOIN public.resolved_source_documents AS document ON document.id = chunk.source_document_id
        WHERE dense_index.index_name = p_dense_index_name
            AND dense_index.status = 'READY'
            AND dense_index.embedding_dimension = 384
            AND dense_index.distance_metric = 'cosine'
            AND embedding.status = 'INDEXED'
            AND vector_dims(embedding.embedding) = 384
            AND document.usage_policy = ANY(p_usage_policies)
            AND (document.effective_from IS NULL OR document.effective_from <= p_as_of_date)
            AND (document.effective_to IS NULL OR document.effective_to >= p_as_of_date)
        ORDER BY embedding.embedding::vector(384) <=> p_query_embedding, chunk.id
        LIMIT LEAST(GREATEST(p_top_k, 1), 50);
    ELSIF vector_dims(p_query_embedding) = 1536 THEN
        RETURN QUERY
        SELECT
            chunk.id,
            document.id,
            chunk.document_structure_id,
            dense_index.id,
            chunk.chunk_key,
            chunk.content,
            1 - (embedding.embedding <=> p_query_embedding),
            chunk.node_id,
            chunk.block_id,
            chunk.chunk_type,
            chunk.start_offset,
            chunk.end_offset,
            chunk.metadata,
            document.source_id,
            document.source_record_id,
            document.source_snapshot_id,
            document.title,
            document.language,
            document.source_url,
            document.issued_on,
            document.effective_from,
            document.effective_to,
            document.effect_status_reported,
            document.usage_policy,
            document.raw_metadata
        FROM public.dense_chunk_embeddings AS embedding
        JOIN public.dense_indexes AS dense_index ON dense_index.id = embedding.dense_index_id
        JOIN public.retrieval_chunks AS chunk ON chunk.id = embedding.retrieval_chunk_id
        JOIN public.resolved_source_documents AS document ON document.id = chunk.source_document_id
        WHERE dense_index.index_name = p_dense_index_name
            AND dense_index.status = 'READY'
            AND dense_index.embedding_dimension = 1536
            AND dense_index.distance_metric = 'cosine'
            AND embedding.status = 'INDEXED'
            AND vector_dims(embedding.embedding) = 1536
            AND document.usage_policy = ANY(p_usage_policies)
            AND (document.effective_from IS NULL OR document.effective_from <= p_as_of_date)
            AND (document.effective_to IS NULL OR document.effective_to >= p_as_of_date)
        ORDER BY embedding.embedding::vector(1536) <=> p_query_embedding, chunk.id
        LIMIT LEAST(GREATEST(p_top_k, 1), 50);
    ELSE
        RAISE EXCEPTION 'Unsupported query embedding dimension: %', vector_dims(p_query_embedding);
    END IF;
END;
$$;
