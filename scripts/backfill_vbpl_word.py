"""Preview or import externally sourced Word documents into existing VBPL records."""

import argparse
import asyncio
import csv
import hashlib
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit

import psycopg
from dotenv import load_dotenv
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from src.application.services.vbpl_document_ingestion_service import MARKDOWN_CONTENT_TYPE, VBPL_STORAGE_BUCKET
from src.application.services.vbpl_markdown_indexing_service import VbplMarkdownIndexingService
from src.applications.tillegal.ingestion.crawler.parsers.html_to_markdown import clean_legal_markdown
from src.applications.tillegal.ingestion.crawler.parsers.word_to_markdown import convert_word_with_source_text
from src.core.config import load_settings
from src.integrations.database.repositories.chunk_repository import ChunkRepository
from src.integrations.database.repositories.dense_index_repository import DenseIndexRepository
from src.integrations.database.repositories.parsed_document_repository import ParsedDocumentRepository
from src.integrations.database.repositories.sparse_index_repository import SparseIndexRepository
from src.integrations.database.session import create_supabase_client
from src.integrations.database.supabase.storage import SupabaseObjectStorage


def read_manifest(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if not {"source_record_id", "file", "source_url"} <= set(reader.fieldnames or []):
            raise ValueError("Expected CSV columns: source_record_id,file,source_url")
        entries = []
        seen = set()
        for row in reader:
            record_id, filename, url = ((row[k] or "").strip() for k in ("source_record_id", "file", "source_url"))
            if not re.fullmatch(r"[0-9]+", record_id) or record_id in seen:
                raise ValueError(f"Invalid or duplicate source_record_id on CSV line {reader.line_num}")
            if Path(filename).suffix.lower() not in {".doc", ".docx"}:
                raise ValueError(f"{record_id}: expected a .doc or .docx file")
            if urlsplit(url).scheme not in {"https", "http"} or not urlsplit(url).hostname:
                raise ValueError(f"{record_id}: invalid source_url")
            seen.add(record_id)
            entries.append((record_id, path.parent / filename, url))
    if not entries:
        raise ValueError("Empty manifest")
    return entries


def file_entry(record_id, name, data, mime):
    digest = hashlib.sha256(data).hexdigest()
    key = f"vbpl/{record_id}/{digest}/origin{Path(name).suffix.lower()}"
    return dict(
        file_name=name, storage_ref=f"{VBPL_STORAGE_BUCKET}/{key}", sha256=digest, size=len(data), content_type=mime
    )


async def process(db, entry, preview_dir, settings, storage, indexer, *, use_preview=False):
    record_id, path, url = entry
    with db.transaction():
        query = """SELECT id, title, document_number, issuing_authority, issued_on,
                          raw_content_ref, raw_content_sha256, raw_metadata
                   FROM public.source_documents WHERE source_id='vbpl' AND source_record_id=%s"""
        row = db.execute(query + (" FOR UPDATE" if storage else ""), (record_id,)).fetchone()
        if not row:
            raise ValueError("VBPL record not found")
        metadata = row["raw_metadata"] or {}
        files = metadata.get("stored_files") or []
        pending = metadata.get("word_backfill_pending_index")
        if pending and storage:
            ref = row["raw_content_ref"]
            if not ref or pending != row["raw_content_sha256"] or not ref.startswith(VBPL_STORAGE_BUCKET + "/"):
                raise ValueError("Pending index does not match current Markdown")
            data = storage.download(VBPL_STORAGE_BUCKET, ref.split("/", 1)[1])
            if hashlib.sha256(data).hexdigest() != pending:
                raise ValueError("Stored Markdown checksum mismatch")
            markdown = data.decode("utf-8")
        elif row["raw_content_ref"] or any(f.get("role") == "normalized_markdown" for f in files):
            print(f"{record_id}: skipped (existing content reference or normalized Markdown)")
            return
        else:
            word = path.read_bytes()
            preview_path = preview_dir / f"{record_id}.md"
            print(
                f"{record_id}: {row['title']} | {row['document_number']} | {row['issuing_authority']} | {row['issued_on']}"
            )
            if use_preview:
                data = preview_path.read_bytes()
                markdown = data.decode("utf-8")
            else:
                converted, word_text = convert_word_with_source_text(
                    word, path.name, settings.vbpl.doc_conversion_timeout_seconds
                )
                markdown = clean_legal_markdown(converted)
                data = markdown.encode("utf-8")
                number = re.sub(r"\s+", "", row["document_number"] or "").casefold()
                # VBPL sometimes stores Cyrillic С in place of Latin C in document numbers.
                number = number.replace("\u0441", "c")
                # The administrative header can contain the only occurrence of the number.
                source_text = re.sub(r"\s+", "", word_text).casefold().replace("\u0441", "c")
                if not number or number not in source_text:
                    print(f"{record_id}: WARNING: document number not found in Word text")
            if not markdown.removeprefix("\ufeff").strip():
                raise ValueError("Empty normalized Markdown")
            if not storage:
                preview_dir.mkdir(parents=True, exist_ok=True)
                preview_path.write_bytes(data)
                return
            mime = (
                "application/msword"
                if path.suffix.lower() == ".doc"
                else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            )
            source = file_entry(record_id, path.name, word, mime)
            source.update(role="external_word", source_url=url)
            md = file_entry(record_id, "origin.md", data, MARKDOWN_CONTENT_TYPE)
            md.update(
                role="normalized_markdown",
                source_file_name=path.name,
                source_storage_ref=source["storage_ref"],
                source_sha256=source["sha256"],
            )
            for item, content in ((source, word), (md, data)):
                storage.upload(VBPL_STORAGE_BUCKET, item["storage_ref"].split("/", 1)[1], content, item["content_type"])
            pending = md["sha256"]
            metadata.update(stored_files=[*files, source, md], word_backfill_pending_index=pending)
            metadata.pop("markdown_skipped_reason", None)
            db.execute(
                """UPDATE public.source_documents SET raw_content_ref=%s, raw_content_sha256=%s,
                          raw_metadata=%s, updated_at=now() WHERE id=%s""",
                (md["storage_ref"], pending, Jsonb(metadata), row["id"]),
            )

    await indexer.index(row["id"], row["title"], markdown)
    db.execute(
        """UPDATE public.source_documents SET raw_metadata=raw_metadata-'word_backfill_pending_index',
                  updated_at=now() WHERE id=%s AND raw_metadata->>'word_backfill_pending_index'=%s""",
        (row["id"], pending),
    )
    print(f"{record_id}: indexed")


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--preview-dir", type=Path, default=Path("tmp/vbpl-word-preview"))
    parser.add_argument("--apply", action="store_true", help="Upload, update the existing record and index it")
    parser.add_argument("--use-preview", action="store_true", help="Apply reviewed Markdown instead of converting Word")
    args = parser.parse_args()
    if args.use_preview and not args.apply:
        parser.error("--use-preview requires --apply")
    entries = read_manifest(args.manifest)
    load_dotenv()
    settings = load_settings()
    storage = indexer = None
    if args.apply:
        if not settings.supabase.service_role_key:
            raise ValueError("SUPABASE_SERVICE_ROLE_KEY is required for --apply")
        client = create_supabase_client(settings.supabase)
        storage = SupabaseObjectStorage(client)
        indexer = VbplMarkdownIndexingService(
            ParsedDocumentRepository(client),
            ChunkRepository(client),
            DenseIndexRepository(client),
            settings.vbpl,
            sparse_indexes=SparseIndexRepository(client),
        )
    failures = 0
    with psycopg.connect(os.environ["DATABASE_URL"], autocommit=True, row_factory=dict_row) as db:
        for entry in entries:
            try:
                # Serialize apply/retry, including indexing, without holding a row lock during indexing.
                if args.apply:
                    db.execute("SELECT pg_advisory_lock(hashtextextended(%s, 0))", ("vbpl-word:" + entry[0],))
                try:
                    await process(db, entry, args.preview_dir, settings, storage, indexer, use_preview=args.use_preview)
                finally:
                    if args.apply:
                        db.execute("SELECT pg_advisory_unlock(hashtextextended(%s, 0))", ("vbpl-word:" + entry[0],))
            except Exception as exc:
                failures += 1
                print(f"{entry[0]}: ERROR: {exc}", file=sys.stderr)
    return int(bool(failures))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(asyncio.run(main()))
