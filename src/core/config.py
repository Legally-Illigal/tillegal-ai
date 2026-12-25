"""Load and validate application configuration."""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Literal

import yaml
from dotenv import load_dotenv
from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator

from src.core.constants import DEFAULT_SERVICE_NAME
from src.core.exceptions import ConfigurationError

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "configs" / "app.yaml"


class StrictConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ApplicationSettings(StrictConfig):
    name: str = DEFAULT_SERVICE_NAME
    env: str = "development"
    host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1, le=65535)
    debug: bool = False
    log_level: Literal["CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"] = "INFO"


class APISettings(StrictConfig):
    timeout_seconds: float = Field(default=120, gt=0)
    max_body_size_mb: int = Field(default=25, ge=1)


class SecuritySettings(StrictConfig):
    redact_secrets: bool = True
    cors_allowed_origins: list[str] = Field(default_factory=list)
    consultation_service_token: SecretStr | None = Field(default=None, repr=False)

    @field_validator("consultation_service_token")
    @classmethod
    def nonblank_service_token(cls, value):
        if value is not None and not value.get_secret_value().strip():
            raise ValueError("AI_SERVICE_TOKEN must not be blank")
        return value


class SupabaseSettings(StrictConfig):
    url: AnyHttpUrl | None = None
    service_role_key: SecretStr | None = None
    anon_key: SecretStr | None = None
    database_url: SecretStr | None = None
    auto_migrate: bool = False

    @field_validator("url", mode="before")
    @classmethod
    def empty_url_is_unset(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("service_role_key", "anon_key", "database_url", mode="before")
    @classmethod
    def empty_key_is_unset(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @model_validator(mode="after")
    def validate_connection_settings(self) -> SupabaseSettings:
        if (self.url is None) != (self.api_key is None):
            raise ConfigurationError("SUPABASE_URL and a Supabase API key must be configured together")
        if self.auto_migrate and self.database_url is None:
            raise ConfigurationError("DATABASE_URL is required when SUPABASE_AUTO_MIGRATE=true")
        return self

    @property
    def api_key(self) -> SecretStr | None:
        """Prefer the server-only key while allowing an RLS-protected anon key."""
        return self.service_role_key or self.anon_key

    @property
    def is_configured(self) -> bool:
        return self.url is not None and self.api_key is not None


class LangGraphSettings(StrictConfig):
    checkpointer_enabled: bool = False


class VbplCrawlSettings(StrictConfig):
    api_worker_enabled: bool = True
    search_action_id: str = Field(
        default="409f33adb14770dd050353aa51175adfc249f963bd",
        # Next.js server action IDs: 40 chars on older deployments, 42 on current ones.
        pattern=r"^[a-f0-9]{40,42}$",
    )
    max_sitemap_size_mb: int = Field(default=10, ge=1)
    max_sitemap_count: int = Field(default=100, ge=1)
    sitemap_timeout_seconds: float = Field(default=45, gt=0)
    request_pause_seconds: float = Field(default=0.25, ge=0)
    max_page_size_mb: int = Field(default=5, ge=1)
    max_bundle_size_mb: int = Field(default=5, ge=1)
    max_attachment_size_mb: int = Field(default=100, ge=1)
    page_timeout_seconds: float = Field(default=45, gt=0)
    attachment_timeout_seconds: float = Field(default=90, gt=0)
    doc_conversion_timeout_seconds: float = Field(default=60, gt=0)
    docker_parser_enabled: bool = False
    docker_parser_image: str = "vbpl-parser:1.0"
    docker_parser_timeout_seconds: float = Field(default=240, gt=0)
    worker_poll_interval_seconds: float = Field(default=5, gt=0)
    worker_lease_seconds: int = Field(default=180, ge=1)
    worker_heartbeat_interval_seconds: float = Field(default=45, gt=0)
    checkpoint_interval_seconds: float = Field(default=30, gt=0)
    chunk_max_tokens: int = Field(default=480, ge=16, le=512)
    embedding_batch_size: int = Field(default=32, ge=1, le=256)

    @model_validator(mode="after")
    def validate_worker_lease(self) -> VbplCrawlSettings:
        if self.worker_heartbeat_interval_seconds >= self.worker_lease_seconds:
            raise ConfigurationError("VBPL worker heartbeat interval must be shorter than its lease")
        return self


class OrchestratorSettings(StrictConfig):
    """Server-owned profile. Enabling features never authorizes live I/O."""

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)
    profile: Literal["full", "lean"] = "full"
    retrieval_mode: Literal["bm25", "hybrid"] = "bm25"
    judge_input_token_limit: int = Field(default=15000, ge=8000, le=16000, strict=True)
    judge_batch_max_overlap_tokens: int = Field(default=2000, ge=0, le=8000, strict=True)
    judge_batch_max_cross_checks: int = Field(default=8, ge=1, le=16, strict=True)
    judge_batch_max_cross_requests: int = Field(default=4, ge=0, le=8, strict=True)
    judge_context_mode: Literal["selection", "batch"] = "batch"
    judge_context_pack_enabled: bool = Field(default=False, strict=True)
    judge_pack_reserve_tokens: int = Field(default=512, ge=0, le=15999, strict=True)
    judge_pack_max_counts: int = Field(default=12, ge=2, le=32, strict=True)
    judge_pack_timeout_seconds: float = Field(default=30.0, gt=0, le=120)
    retrieval_connect_timeout_seconds: float = Field(default=5.0, gt=0, le=30)
    retrieval_read_timeout_seconds: float = Field(default=35.0, gt=0, le=120)
    retrieval_timeout_seconds: float = Field(default=50.0, gt=0, le=180)
    search_timeout_seconds: float = Field(default=55.0, gt=0, le=200)
    top_k: int = Field(default=5, ge=1, le=50, strict=True)
    max_search_rounds: int = Field(default=5, ge=1, le=16, strict=True)
    max_judge_searches: int = Field(default=2, ge=0, le=15, strict=True)
    max_judge_retries: int = Field(default=1, ge=0, le=3, strict=True)
    max_summary_retries: int = Field(default=1, ge=0, le=3, strict=True)
    no_progress_patience: int = Field(default=2, ge=1, le=16, strict=True)
    max_draft_revisions: int = Field(default=1, ge=0, le=3, strict=True)
    max_post_verify_searches: int = Field(default=2, ge=0, le=3, strict=True)
    max_verify_retries: int = Field(default=1, ge=0, le=3, strict=True)
    timeout_seconds: float = Field(default=240, gt=0, strict=True)
    verify_enabled: bool = Field(default=True, strict=True)
    expand_verify_context: bool = Field(default=True, strict=True)
    check_temporal: bool = Field(default=False, strict=True)
    repair_enabled: bool = Field(default=True, strict=True)
    live_enabled: bool = Field(default=False, strict=True)
    max_inflight: int = Field(default=2, ge=1, le=32, strict=True)
    verify_max_concurrency: int = Field(default=1, ge=1, le=16, strict=True)
    dense_model_path: str | None = None
    rerank_enabled: bool = Field(default=False, strict=True)
    rerank_model_path: str | None = None

    @model_validator(mode="after")
    def feature_dependencies(self):
        if not (
            self.retrieval_connect_timeout_seconds
            < self.retrieval_read_timeout_seconds
            < self.retrieval_timeout_seconds
            < self.search_timeout_seconds
        ):
            raise ValueError("ORCHESTRATOR_TIMEOUT_HIERARCHY_INVALID")
        if not self.verify_enabled and (self.expand_verify_context or self.check_temporal or self.repair_enabled):
            raise ValueError("ORCHESTRATOR_VERIFY_REQUIRED")
        return self


# Lean pipeline: 3 LLM calls per turn (query -> 1 judge round -> summary).
# Verify/repair/refine are LLM-only stages, so lean disables them outright;
# citation grounding is still preserved because Summary only receives
# usable_evidence_ids approved by the Judge.
# max_judge_retries=1: guided decoding still cannot enforce cross-field
# consistency (evidence id references), and GLM behind vLLM batching is
# occasionally inconsistent at temp=0; one contract-feedback retry recovers it.
LEAN_ORCHESTRATOR_OVERRIDES: dict[str, object] = {
    "max_search_rounds": 1,
    "max_judge_retries": 1,
    "max_summary_retries": 0,
    "no_progress_patience": 1,
    "max_draft_revisions": 0,
    "max_post_verify_searches": 0,
    "max_verify_retries": 0,
    "repair_enabled": False,
    "verify_enabled": False,
    "expand_verify_context": False,
    "check_temporal": False,
}


def lean_orchestrator(base: OrchestratorSettings) -> OrchestratorSettings:
    """Derive a lean runtime profile from an existing one, keeping retrieval wiring."""
    values = base.model_dump()
    values["profile"] = "lean"
    values.update(LEAN_ORCHESTRATOR_OVERRIDES)
    return OrchestratorSettings.model_validate(values)


class AppSettings(StrictConfig):
    orchestrator: OrchestratorSettings = Field(default_factory=OrchestratorSettings)
    app: ApplicationSettings = Field(default_factory=ApplicationSettings)
    api: APISettings = Field(default_factory=APISettings)
    security: SecuritySettings = Field(default_factory=SecuritySettings)
    supabase: SupabaseSettings = Field(default_factory=SupabaseSettings)
    langgraph: LangGraphSettings = Field(default_factory=LangGraphSettings)
    vbpl: VbplCrawlSettings = Field(default_factory=VbplCrawlSettings)

    @model_validator(mode="after")
    def validate_checkpointer_settings(self) -> AppSettings:
        if self.langgraph.checkpointer_enabled and self.supabase.database_url is None:
            raise ConfigurationError("DATABASE_URL is required when LANGGRAPH_CHECKPOINTER_ENABLED=true")
        return self


def load_settings(
    config_path: Path | None = None,
    environ: Mapping[str, str] | None = None,
) -> AppSettings:
    """Load YAML settings and apply supported environment variable overrides."""
    if environ is None:
        load_dotenv(override=False)
        env = os.environ
    else:
        env = environ

    configured_path = config_path or (Path(env["CONFIG_FILE"]) if env.get("CONFIG_FILE") else DEFAULT_CONFIG_PATH)
    raw_config = yaml.safe_load(configured_path.read_text(encoding="utf-8"))
    if raw_config is None:
        raw_config = {}
    if not isinstance(raw_config, dict):
        raise ConfigurationError(f"Configuration root in {configured_path} must be a YAML mapping")

    config = dict(raw_config)
    for section in ("app", "api", "security", "supabase", "langgraph", "vbpl", "orchestrator"):
        value = config.get(section, {})
        if not isinstance(value, dict):
            raise ConfigurationError(f"Configuration section '{section}' must be a YAML mapping")
        config[section] = dict(value)

    app_overrides = {
        "APP_NAME": "name",
        "APP_ENV": "env",
        "HOST": "host",
        "PORT": "port",
        "DEBUG": "debug",
        "LOG_LEVEL": "log_level",
    }
    for env_key, setting_key in app_overrides.items():
        if env_key in env:
            config["app"][setting_key] = env[env_key]

    api_overrides = {
        "API_TIMEOUT_SECONDS": "timeout_seconds",
        "API_MAX_BODY_SIZE_MB": "max_body_size_mb",
    }
    for env_key, setting_key in api_overrides.items():
        if env_key in env:
            config["api"][setting_key] = env[env_key]

    supabase_overrides = {
        "SUPABASE_URL": "url",
        "SUPABASE_SERVICE_ROLE_KEY": "service_role_key",
        "SUPABASE_ANON_KEY": "anon_key",
        "DATABASE_URL": "database_url",
        "SUPABASE_AUTO_MIGRATE": "auto_migrate",
    }
    for env_key, setting_key in supabase_overrides.items():
        if env_key in env:
            config["supabase"][setting_key] = env[env_key]

    if "LANGGRAPH_CHECKPOINTER_ENABLED" in env:
        checkpointer_value = env["LANGGRAPH_CHECKPOINTER_ENABLED"].strip().lower()
        if checkpointer_value not in {"true", "false"}:
            raise ConfigurationError("LANGGRAPH_CHECKPOINTER_ENABLED must be either 'true' or 'false'")
        config["langgraph"]["checkpointer_enabled"] = checkpointer_value == "true"

    vbpl_overrides = {
        "VBPL_API_WORKER_ENABLED": "api_worker_enabled",
        "VBPL_SEARCH_ACTION_ID": "search_action_id",
        "VBPL_MAX_SITEMAP_SIZE_MB": "max_sitemap_size_mb",
        "VBPL_MAX_SITEMAP_COUNT": "max_sitemap_count",
        "VBPL_SITEMAP_TIMEOUT_SECONDS": "sitemap_timeout_seconds",
        "VBPL_REQUEST_PAUSE_SECONDS": "request_pause_seconds",
        "VBPL_MAX_PAGE_SIZE_MB": "max_page_size_mb",
        "VBPL_MAX_BUNDLE_SIZE_MB": "max_bundle_size_mb",
        "VBPL_MAX_ATTACHMENT_SIZE_MB": "max_attachment_size_mb",
        "VBPL_PAGE_TIMEOUT_SECONDS": "page_timeout_seconds",
        "VBPL_ATTACHMENT_TIMEOUT_SECONDS": "attachment_timeout_seconds",
        "VBPL_DOC_CONVERSION_TIMEOUT_SECONDS": "doc_conversion_timeout_seconds",
        "VBPL_WORKER_POLL_INTERVAL_SECONDS": "worker_poll_interval_seconds",
        "VBPL_WORKER_LEASE_SECONDS": "worker_lease_seconds",
        "VBPL_WORKER_HEARTBEAT_INTERVAL_SECONDS": "worker_heartbeat_interval_seconds",
        "VBPL_CHECKPOINT_INTERVAL_SECONDS": "checkpoint_interval_seconds",
        "VBPL_CHUNK_MAX_TOKENS": "chunk_max_tokens",
        "VBPL_EMBEDDING_BATCH_SIZE": "embedding_batch_size",
    }
    for env_key, setting_key in vbpl_overrides.items():
        if env_key in env:
            config["vbpl"][setting_key] = env[env_key]

    if "SUPABASE_AUTO_MIGRATE" in env:
        auto_migrate_value = env["SUPABASE_AUTO_MIGRATE"].strip().lower()
        if auto_migrate_value not in {"true", "false"}:
            raise ConfigurationError("SUPABASE_AUTO_MIGRATE must be either 'true' or 'false'")
        config["supabase"]["auto_migrate"] = auto_migrate_value == "true"

    if "DEBUG" in env:
        debug_value = env["DEBUG"].strip().lower()
        if debug_value not in {"true", "false"}:
            raise ConfigurationError("DEBUG must be either 'true' or 'false'")
        config["app"]["debug"] = debug_value == "true"

    if "AI_SERVICE_TOKEN" in env:
        config["security"]["consultation_service_token"] = env["AI_SERVICE_TOKEN"]

    orch = config["orchestrator"]
    requested_profile = env.get("ORCHESTRATOR_PROFILE") or orch.get("profile", "full")
    if requested_profile == "lean":
        orch.update(LEAN_ORCHESTRATOR_OVERRIDES)

    def apply_orchestrator_env():
        for key, field in OrchestratorSettings.model_fields.items():
            env_key = "ORCHESTRATOR_" + key.upper()
            if env_key not in env:
                continue
            raw = env[env_key]
            try:
                if field.annotation is bool:
                    if raw.strip().lower() not in {"true", "false"}:
                        raise ValueError()
                    value = raw.strip().lower() == "true"
                elif field.annotation is int:
                    value = int(raw)
                elif field.annotation is float:
                    value = float(raw)
                else:
                    value = raw
            except (ValueError, TypeError):
                raise ConfigurationError(env_key + " has an invalid value") from None
            orch[key] = value

    apply_orchestrator_env()

    return AppSettings.model_validate(config)
