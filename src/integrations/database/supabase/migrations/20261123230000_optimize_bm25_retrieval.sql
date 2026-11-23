-- Migration: Tối ưu index và hiệu năng BM25 sparse retrieval

CREATE INDEX IF NOT EXISTS idx_sparse_postings_lower_term 
ON public.sparse_postings (sparse_index_id, lower(term));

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
    matched_postings AS (
        SELECT
            posting.sparse_chunk_document_id,
            posting.term,
            posting.term_frequency
        FROM public.sparse_postings AS posting
        JOIN selected_index ON selected_index.id = posting.sparse_index_id
        JOIN query_terms ON query_terms.term = posting.term
    ),
    term_dfs AS (
        SELECT
            term,
            count(DISTINCT sparse_chunk_document_id)::DOUBLE PRECISION AS document_frequency
        FROM matched_postings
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
        FROM matched_postings p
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
    JOIN public.source_documents src ON src.id = c.source_document_id
    WHERE src.usage_policy = ANY(p_usage_policies)
        AND (src.effective_from IS NULL OR src.effective_from <= p_as_of_date)
        AND (src.effective_to IS NULL OR src.effective_to >= p_as_of_date)
    ORDER BY s.score DESC, d.retrieval_chunk_id
    LIMIT LEAST(GREATEST(p_top_k, 1), 50);
$$;

REVOKE ALL ON FUNCTION public.search_sparse_legal_chunks(
    TEXT[], TEXT, INTEGER, DATE, TEXT[]
) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.search_sparse_legal_chunks(
    TEXT[], TEXT, INTEGER, DATE, TEXT[]
) TO service_role;
