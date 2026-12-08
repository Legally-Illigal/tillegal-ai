"""Document-level SELECT adapter. No RPC, DDL, writes or current-advice date filters."""

import psycopg
from psycopg.rows import dict_row

from src.application.services.document_lookup import DocumentLookupError, select_document
from src.application.services.document_selection import select_chunks
from src.applications.tillegal.agents.query.document import number_key
from src.integrations.database.repositories.rpc import DatabaseRepositoryError

SOURCE_SQL = r"""SELECT id,document_number,document_type,issuing_authority,title,usage_policy,
source_id,source_record_id,source_snapshot_id,source_url,language,issued_on,
effective_from,effective_to,effect_status_reported,raw_metadata
FROM public.source_documents WHERE
regexp_replace(lower(regexp_replace(translate(normalize(document_number,NFC),'–—','--'),
'\s','','g')),'^0+([0-9])','\1')=%s
ORDER BY id LIMIT 51"""


class DocumentLookupRepository:
    def __init__(self, dsn):
        self._dsn = dsn

    def resolve(self, target, request):
        try:
            with psycopg.connect(
                self._dsn.get_secret_value(),
                connect_timeout=3,
                options="-c statement_timeout=1500 -c lock_timeout=500",
                row_factory=dict_row,
            ) as db:
                db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                sources = db.execute(SOURCE_SQL, (number_key(target.number),)).fetchall()
                if len(sources) > 50:
                    raise DocumentLookupError("DOCUMENT_LOOKUP_SOURCE_BUDGET")
                source = select_document(sources, target, request.allowed_usage_policies)
                if source is None:
                    return None
                rows = db.execute(
                    """SELECT id,source_document_id,document_structure_id,chunk_key,content,
                    content_sha256,node_id,block_id,chunk_type,start_offset,end_offset,metadata,ordinal,
                    count(*) OVER() AS total_chunks,
                    min(document_structure_id::text) OVER() AS first_structure,
                    max(document_structure_id::text) OVER() AS last_structure
                    FROM public.retrieval_chunks WHERE source_document_id=%s
                    ORDER BY ordinal,id LIMIT %s""",
                    (source["id"], 501),
                ).fetchall()
                if not rows or rows[0]["first_structure"] != rows[0]["last_structure"]:
                    raise DocumentLookupError("DOCUMENT_LOOKUP_CONTENT_UNRESOLVED")
                total = rows[0]["total_chunks"]
                if total > 500 or sum(len(r["content"]) for r in rows) > 1000000:
                    raise DocumentLookupError("DOCUMENT_LOOKUP_SOURCE_BUDGET")
                rows = select_chunks(rows, request.query, request.top_k)
                if not rows:
                    raise DocumentLookupError("DOCUMENT_LOOKUP_RELEVANT_CONTENT_NOT_FOUND")
                observation = db.execute("""SELECT transaction_timestamp() AS observed_at,
                    txid_current_snapshot()::text AS database_snapshot""").fetchone()
                return source, rows, {**observation, "total_chunks": total}
        except psycopg.Error:
            raise DatabaseRepositoryError("Document identity SELECT failed") from None
