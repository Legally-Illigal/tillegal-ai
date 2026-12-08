"""Bounded read-only exact lookup over a single PostgreSQL snapshot."""

import psycopg
from psycopg.rows import dict_row

from src.application.services.exact_lookup import ExactLookupError, select_provision, select_source
from src.integrations.database.repositories.rpc import DatabaseRepositoryError


class ExactLookupRepository:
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
                sources = db.execute(
                    """SELECT id,canonical_document_id,document_number,document_type,
                      issuing_authority,title,usage_policy,
                      source_id,source_record_id,source_snapshot_id,source_url,language,issued_on,
                      effective_from,effective_to,effect_status_reported,raw_metadata
                      FROM public.resolved_source_documents WHERE lower(document_number)=lower(%s) LIMIT 51""",
                    (target.number,),
                ).fetchall()
                if len(sources) > 50:
                    raise ExactLookupError("EXACT_LOOKUP_SOURCE_BUDGET")
                source = select_source(sources, target, request)
                structures = db.execute(
                    "SELECT id FROM public.document_structures WHERE source_document_id=%s LIMIT 2", (source["id"],)
                ).fetchall()
                if len(structures) != 1:
                    raise ExactLookupError("EXACT_LOOKUP_STRUCTURE_UNRESOLVED")
                params = (structures[0]["id"],)
                nodes = db.execute(
                    """SELECT node_id,parent_node_id,kind,label FROM public.document_nodes
                    WHERE document_structure_id=%s LIMIT 2001""",
                    params,
                ).fetchall()
                blocks = db.execute(
                    """SELECT block_id,node_id,block_type,content,ordinal,start_offset,end_offset
                    FROM public.document_blocks
                    WHERE document_structure_id=%s LIMIT 2001""",
                    params,
                ).fetchall()
                chunks = db.execute(
                    """SELECT id,source_document_id,document_structure_id,chunk_key,content,
                    content_sha256,node_id,block_id,chunk_type,start_offset,end_offset,metadata,ordinal
                    FROM public.retrieval_chunks WHERE document_structure_id=%s AND source_document_id=%s LIMIT 2001""",
                    (*params, source["id"]),
                ).fetchall()
                if max(map(len, (nodes, blocks, chunks))) > 2000:
                    raise ExactLookupError("EXACT_LOOKUP_STRUCTURE_BUDGET")
                selected, binding = select_provision(
                    nodes, blocks, chunks, target, request.top_k, source=source, structure_id=params[0]
                )
                return source, selected, binding
        except (ValueError, KeyError, TypeError) as exc:
            if isinstance(exc, ExactLookupError):
                raise
            raise ExactLookupError("EXACT_LOOKUP_REPRESENTATION_UNVERIFIED") from None
        except psycopg.Error:
            raise DatabaseRepositoryError("Exact legal lookup read failed") from None
