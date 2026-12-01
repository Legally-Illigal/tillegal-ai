-- PROPOSAL ONLY. Do not apply to shared Supabase without lead/domain review.
-- Observations are reported metadata, NOT authenticated exact-passage legal proofs.
CREATE TABLE IF NOT EXISTS public.source_metadata_observations (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    source_document_id UUID NOT NULL REFERENCES public.source_documents(id),
    observed_at TIMESTAMPTZ NOT NULL,
    source_url TEXT NOT NULL,
    retrieved_content_sha256 TEXT NOT NULL CHECK (retrieved_content_sha256 ~ '^[0-9a-f]{64}$'),
    source_snapshot_ref TEXT,
    reported_effective_from DATE,
    reported_effective_to DATE,
    reported_status TEXT,
    observation_provenance JSONB NOT NULL,
    CHECK (reported_effective_to IS NULL OR reported_effective_from IS NULL
           OR reported_effective_to >= reported_effective_from)
);
-- No writes/backfill, date inference, trusted boolean or legal proof creation here.
-- Append-only writer roles, RLS/grants, signature verification and legal lineage
-- require a separate reviewed ingestion design before any production deployment.
