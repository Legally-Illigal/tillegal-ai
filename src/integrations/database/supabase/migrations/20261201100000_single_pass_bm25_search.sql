-- Migration: Single-pass BM25 scoring cho search_sparse_legal_chunks.
--
-- Vấn đề: bản 20261123230000 materialize CTE matched_postings và quét 2 lần
-- (term_dfs + scored_candidates), với count(DISTINCT ...) trên toàn bộ postings.
-- EXPLAIN ANALYZE trên corpus 20.5k documents: ~10.6s/query, 9.9s trong đó là
-- CTE scan 47k+ rows.
--
-- Giải pháp: tính term_frequency theo (document, term) MỘT lần duy nhất,
-- suy ra document_frequency bằng count(*) trên kết quả group-by (vì ràng buộc
-- uq_sparse_posting_term đảm bảo mỗi (doc, term) chỉ có một row, tổng
-- term_frequency không đổi so với bản trước), và thêm index phủ để truy cập
-- index-only mà không cần fetch heap. Ngữ nghĩa điểm BM25 giữ nguyên.

CREATE INDEX IF NOT EXISTS idx_sparse_postings_term_covering
ON public.sparse_postings (sparse_index_id, term)
INCLUDE (sparse_chunk_document_id, term_frequency);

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
