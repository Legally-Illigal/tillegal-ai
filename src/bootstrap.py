"""Create the FastAPI application and wire runtime components."""

import asyncio
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from supabase import Client

from src.api.middleware.error_handling import install_consultation_handlers
from src.api.middleware.request_context import RequestContextMiddleware
from src.api.routes.chat import router as chat_router
from src.api.routes.health import router as health_router
from src.api.routes.ingestion import router as ingestion_router
from src.application.services.chat_service import ChatService
from src.application.services.vbpl_document_ingestion_service import VbplDocumentIngestionService
from src.application.services.vbpl_markdown_indexing_service import VbplMarkdownIndexingService
from src.core.config import AppSettings, load_settings
from src.core.identifiers import new_id
from src.framework.observability.logging import configure_logging
from src.integrations.database.migrator import run_supabase_migrations
from src.integrations.database.repositories.chunk_repository import ChunkRepository
from src.integrations.database.repositories.crawl_job_repository import CrawlJobRepository
from src.integrations.database.repositories.dense_index_repository import DenseIndexRepository
from src.integrations.database.repositories.parsed_document_repository import ParsedDocumentRepository
from src.integrations.database.repositories.source_document_repository import SourceDocumentRepository
from src.integrations.database.repositories.sparse_index_repository import SparseIndexRepository
from src.integrations.database.session import create_supabase_client
from src.integrations.database.supabase.storage import SupabaseObjectStorage
from src.integrations.database.transaction import PostgresTransactionManager
from src.integrations.langgraph.postgres_checkpointer import PostgresCheckpointer
from src.workers.tasks import VbplCrawlWorker


async def _warm_retrieval_service(retrieval_service) -> None:
    """Best-effort cold-start absorber: hybrid search loads the dense embedder
    and reranker checkpoints (~900MB) lazily on the first search, which can
    exceed the per-stage rerank timeout once after a server restart. One
    trivial search at startup keeps that cost off the first real user request.
    Failures are silently ignored."""
    from datetime import date

    from src.applications.tillegal.retrieval.contracts import RetrievalRequest

    try:
        await retrieval_service.search(
            RetrievalRequest(
                query="nhãn hiệu là gì",
                mode="hybrid",
                top_k=1,
                as_of_date=date.today(),
                allowed_usage_policies=("EXPERIMENTAL_ONLY",),
            )
        )
    except Exception:
        pass


async def _warm_llm_provider() -> None:
    """Best-effort cold-start absorber: first litellm call in a process pays ~10s of
    SDK/provider initialization. One trivial request to the configured provider at
    startup keeps that cost off the first real user request. Failures are silently
    ignored."""
    import os

    from pydantic import SecretStr

    provider = (os.environ.get("LLM_PROVIDER") or "gemini").strip().lower()
    if provider == "viettel":
        from src.framework.llm.providers.viettel_adapter import ViettelStructuredCompletion

        api_key = os.environ.get("VIETTEL_API_KEY")
        base_url = os.environ.get("VIETTEL_BASE_URL")
        model = os.environ.get("VIETTEL_MODEL")
        if not api_key or not api_key.strip() or not base_url or not model:
            return
        completion = ViettelStructuredCompletion(
            SecretStr(api_key), base_url=base_url, configured_model=model, timeout_seconds=30, max_output_tokens=128
        )
        try:
            await completion(model=model, system="", user="ping", schema={"type": "object"})
        except Exception:
            pass
        return

    from src.framework.llm.providers.gemini_adapter import GeminiStructuredCompletion

    api_key = os.environ.get("GOOGLE_API_KEY")
    if not api_key or not api_key.strip():
        return
    completion = GeminiStructuredCompletion(SecretStr(api_key), timeout_seconds=30, max_output_tokens=128)
    model = os.environ.get("GEMINI_MODEL") or "gemini-3.5-flash-lite"
    try:
        await completion(model=model, system="", user="ping", schema={"type": "object"})
    except Exception:
        pass


def create_app(settings: AppSettings | None = None, *, chat_factory=None) -> FastAPI:
    """Build the application using validated configuration."""
    app_settings = settings or load_settings()
    configure_logging(app_settings.app.log_level)

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        retrieval_service = None
        if app_settings.orchestrator.live_enabled and chat_factory is None:
            if application.state.supabase_client is None:
                raise ValueError("QA_RETRIEVAL_CONFIGURATION_REQUIRED")

            client = application.state.supabase_client
            import httpx

            from src.integrations.database.supabase.project_identity import check_exact_database_identity

            profile = app_settings.orchestrator
            transport = getattr(client.postgrest, "session", None)
            if transport is not None:
                transport.timeout = httpx.Timeout(
                    profile.retrieval_read_timeout_seconds, connect=profile.retrieval_connect_timeout_seconds
                )
            dsn = app_settings.supabase.database_url
            check_exact_database_identity(app_settings.supabase.url, dsn)
            # One shared service keeps dense/rerank model weights warm across requests;
            # hybrid serving would otherwise reload ~900MB of checkpoints per request.
            dense_model_path = None
            rerank_config = None
            if profile.retrieval_mode == "hybrid":
                if not profile.dense_model_path:
                    raise ValueError("ORCHESTRATOR_HYBRID_DENSE_MODEL_REQUIRED")
                dense_model_path = Path(profile.dense_model_path)
            if profile.rerank_enabled:
                from src.applications.tillegal.retrieval.reranking_models import RerankConfig

                if not profile.rerank_model_path:
                    raise ValueError("ORCHESTRATOR_RERANK_MODEL_PATH_REQUIRED")
                rerank_config = RerankConfig(
                    enabled=True,
                    # Reranker picks the best top_k out of this many hybrid
                    # candidates; a wide pool keeps recall high, while the
                    # 128KB judge projection ceiling + prune bound input growth.
                    candidate_pool=20,
                    model_path=Path(profile.rerank_model_path),
                )
            from src.retrieval_bootstrap import create_retrieval_service

            retrieval_service = create_retrieval_service(
                app_settings.supabase,
                dense_model_path=dense_model_path,
                rerank_config=rerank_config,
                timeout_seconds=profile.retrieval_timeout_seconds,
                connect_timeout_seconds=profile.retrieval_connect_timeout_seconds,
                read_timeout_seconds=profile.retrieval_read_timeout_seconds,
            )
        application.state.chat_service = ChatService(
            app_settings, factory=chat_factory, retrieval_service=retrieval_service
        )
        llm_warmup_task: asyncio.Task[None] | None = None
        if app_settings.orchestrator.live_enabled and chat_factory is None:
            llm_warmup_task = asyncio.create_task(_warm_llm_provider(), name="llm-warmup")
        retrieval_warmup_task: asyncio.Task[None] | None = None
        if retrieval_service is not None and profile.retrieval_mode == "hybrid":
            retrieval_warmup_task = asyncio.create_task(
                _warm_retrieval_service(retrieval_service), name="retrieval-warmup"
            )
        if app_settings.supabase.auto_migrate:
            database_url = app_settings.supabase.database_url
            if database_url is None:
                raise ValueError("DATABASE_URL is required when SUPABASE_AUTO_MIGRATE=true")
            await run_supabase_migrations(database_url)

        checkpointer: PostgresCheckpointer | None = None
        if app_settings.langgraph.checkpointer_enabled:
            database_url = app_settings.supabase.database_url
            if database_url is None:
                raise ValueError("DATABASE_URL is required when LANGGRAPH_CHECKPOINTER_ENABLED=true")
            checkpointer = PostgresCheckpointer(database_url)
            application.state.langgraph_checkpointer = await checkpointer.open()

        worker_task: asyncio.Task[None] | None = None
        if app_settings.supabase.database_url is not None and app_settings.vbpl.api_worker_enabled:
            supabase_client = application.state.supabase_client
            document_ingestor = (
                _create_vbpl_document_ingestor(supabase_client, app_settings) if supabase_client is not None else None
            )
            worker = VbplCrawlWorker(
                application.state.crawl_job_store,
                document_ingestor=document_ingestor,
                settings=app_settings.vbpl,
            )
            worker_task = asyncio.create_task(
                worker.run_forever(str(new_id())),
                name="vbpl-crawl-worker",
            )

        try:
            yield
        finally:
            await application.state.chat_service.close()
            if llm_warmup_task is not None:
                llm_warmup_task.cancel()
            if retrieval_warmup_task is not None:
                retrieval_warmup_task.cancel()
            if worker_task is not None:
                worker_task.cancel()
                try:
                    await worker_task
                except asyncio.CancelledError:
                    pass
            if checkpointer is not None:
                await checkpointer.close()
            if retrieval_service is not None:
                await asyncio.to_thread(application.state.supabase_client.postgrest.aclose)

    application = FastAPI(
        title=app_settings.app.name,
        debug=app_settings.app.debug,
        docs_url="/docs" if app_settings.app.env == "development" else None,
        redoc_url=None,
        lifespan=lifespan,
    )
    install_consultation_handlers(application)
    application.state.settings = app_settings
    application.state.langgraph_checkpointer = None
    application.state.crawl_job_store = (
        CrawlJobRepository(PostgresTransactionManager(app_settings.supabase.database_url))
        if app_settings.supabase.database_url is not None
        else None
    )
    application.state.supabase_client = (
        create_supabase_client(app_settings.supabase) if app_settings.supabase.is_configured else None
    )
    application.add_middleware(RequestContextMiddleware)
    application.include_router(health_router)
    application.include_router(chat_router)
    application.include_router(ingestion_router)

    allowed_origins: Sequence[str] = app_settings.security.cors_allowed_origins
    if allowed_origins:
        application.add_middleware(
            CORSMiddleware,
            allow_origins=list(allowed_origins),
            allow_credentials=True,
            allow_methods=["GET", "POST"],
            allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
        )

    @application.get("/", include_in_schema=False)
    def get_service_info() -> dict[str, str]:
        return {
            "service": app_settings.app.name,
            "status": "running",
            "environment": app_settings.app.env,
        }

    return application


def _create_vbpl_document_ingestor(supabase_client: Client, settings: AppSettings):
    markdown_indexer = VbplMarkdownIndexingService(
        ParsedDocumentRepository(supabase_client),
        ChunkRepository(supabase_client),
        DenseIndexRepository(supabase_client),
        settings.vbpl,
        sparse_indexes=SparseIndexRepository(supabase_client),
    )
    return VbplDocumentIngestionService(
        SourceDocumentRepository(supabase_client),
        SupabaseObjectStorage(supabase_client),
        settings=settings.vbpl,
        markdown_indexer=markdown_indexer.index,
    ).ingest
