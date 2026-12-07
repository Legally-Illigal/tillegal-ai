-- Reviewed exceptions for the audit only; retrieval and source metadata are unchanged.
CREATE TABLE public.vbpl_distinct_document_pairs (
    left_document_id uuid NOT NULL REFERENCES public.source_documents(id) ON DELETE CASCADE,
    right_document_id uuid NOT NULL REFERENCES public.source_documents(id) ON DELETE CASCADE,
    reason text NOT NULL CHECK (btrim(reason) <> ''),
    reviewed_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (left_document_id, right_document_id),
    CHECK (left_document_id < right_document_id)
);

ALTER TABLE public.vbpl_distinct_document_pairs ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.vbpl_distinct_document_pairs FROM PUBLIC, anon, authenticated;
GRANT SELECT ON public.vbpl_distinct_document_pairs TO service_role;
