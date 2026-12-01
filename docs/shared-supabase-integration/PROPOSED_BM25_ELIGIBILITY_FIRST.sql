-- LEAD REVIEW ONLY: preserve existing exhaustive eligible ranking; not deployed or auto-approved.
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
    term_frequencies AS (
        SELECT
            posting.sparse_chunk_document_id,
            posting.term,
            sum(posting.term_frequency)::DOUBLE PRECISION AS term_frequency
        FROM public.sparse_postings AS posting
        JOIN selected_index ON selected_index.id = posting.sparse_index_id
        JOIN query_terms ON query_terms.term = lower(posting.term)
        GROUP BY posting.sparse_chunk_document_id, posting.term
    ),
    term_document_frequencies AS (
        SELECT
            posting.term,
            count(DISTINCT posting.sparse_chunk_document_id)::DOUBLE PRECISION AS document_frequency
        FROM public.sparse_postings AS posting
        JOIN selected_index ON selected_index.id = posting.sparse_index_id
        JOIN query_terms ON query_terms.term = lower(posting.term)
        GROUP BY posting.term
    ),
    eligible_chunks AS (
        SELECT sparse_document.id, sparse_document.retrieval_chunk_id, sparse_document.token_count
        FROM public.sparse_chunk_documents AS sparse_document
        JOIN selected_index ON selected_index.id = sparse_document.sparse_index_id
        JOIN public.retrieval_chunks AS chunk
            ON chunk.id = sparse_document.retrieval_chunk_id
        JOIN public.source_documents AS document
            ON document.id = chunk.source_document_id
        WHERE sparse_document.status = 'INDEXED'
            AND document.usage_policy = ANY(p_usage_policies)
            AND (document.effective_from IS NULL OR document.effective_from <= p_as_of_date)
            AND (document.effective_to IS NULL OR document.effective_to >= p_as_of_date)
    )
    SELECT
        eligible.retrieval_chunk_id,
        sum(
            ln(
                1 + (
                    selected_index.document_count - term_df.document_frequency + 0.5
                ) / (term_df.document_frequency + 0.5)
            )
            * (
                term_frequency.term_frequency * (selected_index.k1 + 1)
                / (
                    term_frequency.term_frequency
                    + selected_index.k1 * (
                        1 - selected_index.b
                        + selected_index.b * eligible.token_count
                        / GREATEST(selected_index.average_document_length, 1)
                    )
                )
            )
        )::DOUBLE PRECISION AS score
    FROM term_frequencies AS term_frequency
    JOIN eligible_chunks AS eligible
        ON eligible.id = term_frequency.sparse_chunk_document_id
    JOIN term_document_frequencies AS term_df
        ON term_df.term = term_frequency.term
    CROSS JOIN selected_index
    GROUP BY eligible.retrieval_chunk_id
    ORDER BY score DESC, eligible.retrieval_chunk_id
    LIMIT LEAST(GREATEST(p_top_k, 1), 50);
$$;
