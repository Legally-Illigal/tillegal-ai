"""Bounded Verify-only source resolution in enforced read-only PostgreSQL snapshots."""

from dataclasses import dataclass, field
from time import perf_counter
from uuid import UUID

import psycopg
from psycopg.rows import dict_row
from pydantic import SecretStr

from src.applications.tillegal.agents.verify.contracts import VerifyError


@dataclass
class VerifyReadRepository:
    dsn: SecretStr = field(repr=False)
    deadline_seconds: float = 5
    audit: list = field(default_factory=list, init=False)

    def resolve(self, citations: list[dict]) -> dict[str, dict]:
        if len(citations) > 4:
            raise VerifyError("VERIFY_CITATION_LIMIT")
        started = perf_counter()
        result = {}
        audit = {"read_only": False, "rollback": False, "queries": [], "rows": 0}
        connection = None
        try:
            connection = psycopg.connect(
                self.dsn.get_secret_value(), autocommit=True, connect_timeout=3, row_factory=dict_row
            )
            connection.execute("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
            audit["read_only"] = (
                connection.execute("SHOW transaction_read_only").fetchone()["transaction_read_only"] == "on"
            )
            if not audit["read_only"]:
                raise VerifyError("VERIFY_READ_ONLY_REQUIRED")
            connection.execute("SET LOCAL statement_timeout = '1500ms'")
            connection.execute("SET LOCAL lock_timeout = '500ms'")

            def query(name, sql, params):
                remaining = self.deadline_seconds - (perf_counter() - started)
                if remaining <= 0:
                    raise VerifyError("VERIFY_RESOLVER_DEADLINE")
                # Bound each statement by remaining claim deadline as well as the fixed cap.
                ms = max(1, min(1500, int(remaining * 1000)))
                connection.execute("SELECT set_config('statement_timeout', %s, true)", (str(ms),))
                rows = connection.execute(sql, params).fetchall()
                audit["queries"].append({"name": name, "rows": len(rows)})
                audit["rows"] += len(rows)
                return rows

            blocks_left, nodes_left = 40, 60
            for citation in citations:
                doc_id, chunk_id = UUID(citation["document_id"]), UUID(citation["chunk_id"])
                sources = query(
                    "source_by_id",
                    """SELECT id,document_number,title,issuing_authority,source_url,
                    source_snapshot_id,issued_on,effective_from,effective_to,effect_status_reported
                    FROM public.resolved_source_documents WHERE id=%s LIMIT 1""",
                    (doc_id,),
                )
                chunks = query(
                    "chunk_by_id",
                    """SELECT id,source_document_id,document_structure_id,node_id,block_id,
                    content_sha256,ordinal,length(content) AS content_chars
                    FROM public.retrieval_chunks WHERE id=%s LIMIT 1""",
                    (chunk_id,),
                )
                row = {
                    "state": "FOUND" if sources and chunks else "MISSING",
                    "source": sources[0] if sources else None,
                    "chunk": chunks[0] if chunks else None,
                    "blocks": [],
                    "parser_window_complete": False,
                }
                result[citation["citation_id"]] = row
                if not chunks or not sources:
                    continue
                chunk = chunks[0]
                if str(chunk["source_document_id"]) != str(doc_id):
                    row["state"] = "WRONG_SOURCE"
                    continue
                if chunk["content_sha256"] != citation["content_sha256"]:
                    row["state"] = "SNAPSHOT_CHANGED"
                    continue
                structure = query(
                    "structure_identity",
                    """SELECT id,source_document_id,content_sha256,parser_version
                    FROM public.document_structures WHERE id=%s AND source_document_id=%s LIMIT 1""",
                    (chunk["document_structure_id"], doc_id),
                )
                if not structure:
                    continue
                parents = query(
                    "parent_chain",
                    """WITH RECURSIVE chain AS (
                    SELECT node_id,parent_node_id,kind,0 AS depth,ARRAY[node_id] AS path
                    FROM public.document_nodes WHERE document_structure_id=%s AND node_id=%s
                    UNION ALL SELECT p.node_id,p.parent_node_id,p.kind,c.depth+1,c.path||p.node_id
                    FROM public.document_nodes p JOIN chain c ON p.node_id=c.parent_node_id
                    WHERE p.document_structure_id=%s AND c.depth<8 AND NOT p.node_id=ANY(c.path))
                    SELECT node_id,parent_node_id,kind,depth FROM chain ORDER BY depth LIMIT 9""",
                    (chunk["document_structure_id"], chunk["node_id"], chunk["document_structure_id"]),
                )
                row["parents"] = parents
                article = next((x for x in parents if x["kind"] == "article"), None)
                if not article or blocks_left <= 0 or nodes_left <= 0:
                    continue
                nodes = query(
                    "article_descendants",
                    """WITH RECURSIVE tree AS (
                    SELECT node_id,parent_node_id,0 AS depth,ARRAY[node_id] AS path
                    FROM public.document_nodes WHERE document_structure_id=%s AND node_id=%s
                    UNION ALL SELECT n.node_id,n.parent_node_id,t.depth+1,t.path||n.node_id
                    FROM public.document_nodes n JOIN tree t ON n.parent_node_id=t.node_id
                    WHERE n.document_structure_id=%s AND t.depth<8 AND NOT n.node_id=ANY(t.path))
                    SELECT node_id,depth FROM tree LIMIT %s""",
                    (
                        chunk["document_structure_id"],
                        article["node_id"],
                        chunk["document_structure_id"],
                        nodes_left + 1,
                    ),
                )
                nodes_capped = len(nodes) > nodes_left or any(x["depth"] == 8 for x in nodes)
                nodes = nodes[:nodes_left]
                nodes_left -= len(nodes)
                blocks = query(
                    "article_blocks",
                    """SELECT block_id,node_id,ordinal,left(content,12000) AS content,
                    length(content)>12000 AS truncated FROM public.document_blocks
                    WHERE document_structure_id=%s AND node_id=ANY(%s) ORDER BY ordinal,id LIMIT %s""",
                    (chunk["document_structure_id"], [n["node_id"] for n in nodes], blocks_left + 1),
                )
                blocks_capped = len(blocks) > blocks_left
                row["node_cap_hit"] = nodes_capped
                row["block_cap_hit"] = blocks_capped
                row["blocks"] = blocks[:blocks_left]
                blocks_left -= len(row["blocks"])
                row["parser_window_complete"] = bool(blocks) and not (
                    nodes_capped or blocks_capped or any(b["truncated"] for b in blocks)
                )
            return result
        except (psycopg.Error, ValueError, KeyError, TypeError) as exc:
            if isinstance(exc, VerifyError):
                raise
            raise VerifyError("VERIFY_DATABASE_ERROR") from None
        finally:
            if connection is not None:
                try:
                    connection.execute("ROLLBACK")
                    audit["rollback"] = True
                finally:
                    connection.close()
            audit["latency_seconds"] = round(perf_counter() - started, 3)
            self.audit.append(audit)


REVIEWED_BM25_COMPATIBILITY_SHA256 = "6166638d86e2eb48871889791cd4e3597d523d16b74b50250399032df3848b11"

APPROVED_RETRIEVAL_DEFINITIONS = {
    "get_retrieval_chunks": "d06eee2d0d179847ca69c4751c8bae0708f984a6b131de051005d2fc20e70ec9",
    "get_source_document": "8223902ea79a60508691dd85a4e9f8a65d9f48ad5c4b9af7a9475851dd30c5ca",
    "get_sparse_index": "0f5888c726b7dc58d413ae95b8127956b326f0aba9cadf11d166f062e64a0680",
    "search_sparse_legal_chunks": "e375ebce7d77e70b7ec5e40f71f44e3d7d01569f8946fb685e5c437bc122841e",
}

CANONICAL_RETRIEVAL_DEFINITIONS = {
    "get_source_document": "a7876aa64c0e6f905d68a1faac2189842f38cb63508ad86192435d0cabd70e92",
    "search_sparse_legal_chunks": "e13388f188afa6aa822abb8edc8e4312da2f3194f0777e003c95a25f38a03e87",
}
EXCLUSIVE_END_BM25_SHA256 = "e539e141d3001b430e82983486ff27b376cb5e9fc94767652e86826187f8de4e"


def audit_retrieval_functions(dsn: SecretStr) -> dict:
    """Fail closed if the previously reviewed read RPC bodies have changed."""
    from hashlib import sha256

    audit = {"read_only": False, "rollback": False, "functions": []}
    with psycopg.connect(
        dsn.get_secret_value(), autocommit=True, connect_timeout=3, row_factory=dict_row
    ) as connection:
        try:
            connection.execute("BEGIN READ ONLY")
            audit["read_only"] = (
                connection.execute("SHOW transaction_read_only").fetchone()["transaction_read_only"] == "on"
            )
            if not audit["read_only"]:
                raise VerifyError("VERIFY_READ_ONLY_REQUIRED")
            connection.execute("SET LOCAL statement_timeout='1500ms'")
            rows = connection.execute(
                """SELECT p.proname,p.provolatile,p.prosecdef,
                pg_get_functiondef(p.oid) AS definition FROM pg_proc p
                JOIN pg_namespace n ON n.oid=p.pronamespace
                WHERE n.nspname='public' AND p.proname=ANY(%s) LIMIT 8""",
                (list(APPROVED_RETRIEVAL_DEFINITIONS),),
            ).fetchall()
            if len(rows) != len(APPROVED_RETRIEVAL_DEFINITIONS):
                raise VerifyError("VERIFY_RPC_REVIEW_REQUIRED")
            for row in rows:
                h = sha256(row["definition"].encode()).hexdigest()
                name = row["proname"]
                reviewed = {APPROVED_RETRIEVAL_DEFINITIONS[name]}
                if name in CANONICAL_RETRIEVAL_DEFINITIONS:
                    reviewed.add(CANONICAL_RETRIEVAL_DEFINITIONS[name])
                if name == "search_sparse_legal_chunks":
                    reviewed.update({REVIEWED_BM25_COMPATIBILITY_SHA256, EXCLUSIVE_END_BM25_SHA256})
                if (
                    row["provolatile"] != "s"
                    or row["prosecdef"]
                    or h not in reviewed
                ):
                    raise VerifyError("VERIFY_RPC_REVIEW_REQUIRED")
                audit["functions"].append({"name": row["proname"], "sha256": h, "definition_reviewed": True})
        finally:
            connection.execute("ROLLBACK")
            audit["rollback"] = True
    return audit
