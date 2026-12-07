-- effective_to is the first date on which the document is no longer in force.
COMMENT ON COLUMN public.source_documents.effective_to IS 'First date no longer in force, as reported by the source.';
COMMENT ON COLUMN public.canonical_documents.effective_to IS 'First date no longer in force, as verified from the cited source.';

-- Correct only the reviewed canonical record entered under the old inclusive convention.
UPDATE public.canonical_documents AS canonical
SET effective_to = DATE '2025-12-30'
WHERE canonical.document_number = '105/2006/NĐ-CP'
  AND canonical.effective_to = DATE '2025-12-29'
  AND EXISTS (
      SELECT 1 FROM public.source_documents AS source
      WHERE source.canonical_document_id = canonical.id
        AND source.source_id = 'vbpl' AND source.source_record_id = '15220'
  );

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
        AND (src.effective_to IS NULL OR src.effective_to > p_as_of_date)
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
            AND (document.effective_to IS NULL OR document.effective_to > p_as_of_date)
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
            AND (document.effective_to IS NULL OR document.effective_to > p_as_of_date)
        ORDER BY embedding.embedding::vector(1536) <=> p_query_embedding, chunk.id
        LIMIT LEAST(GREATEST(p_top_k, 1), 50);
    ELSE
        RAISE EXCEPTION 'Unsupported query embedding dimension: %', vector_dims(p_query_embedding);
    END IF;
END;
$$;
