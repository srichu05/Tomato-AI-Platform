"""Shared Pydantic settings loaded from environment / .env."""

from functools import lru_cache
from typing import List, Optional

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # --- App ---
    app_env: str = "development"
    log_level: str = "INFO"
    port: int = 8000
    cors_origins: str = "http://localhost:3000"
    allowed_origins: str = ""
    run_in_process_worker: bool = False

    # --- Automated Eval Hooks ---
    enable_eval_hooks: bool = True

    # --- Admin / Auth ---
    admin_api_key: str = "change-me-admin-secret"
    admin_username: str = "admin"
    admin_password: str = "change-me-admin-password"
    api_key_hash_secret: str = ""

    # --- Database (Neon PostgreSQL + pgvector) ---
    database_url: str = ""

    # --- Redis / Queue (Aiven Valkey Free) ---
    redis_url: str = "redis://localhost:6379/0"
    redis_ssl_cert_reqs: str = "required"
    redis_ca_cert_path: Optional[str] = None
    trace_stream_name: str = "tomato:traces"

    # --- LLM Providers ---
    groq_api_key: str = ""
    groq_base_url: str = "https://api.groq.com/openai/v1"
    groq_fast_model: str = "openai/gpt-oss-20b"
    groq_quality_model: str = "openai/gpt-oss-120b"

    gemini_api_key: str = ""
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta/openai"
    gemini_default_model: str = "gemini-3.5-flash-lite"
    gemini_embedding_model: str = "gemini-embedding-001"
    gemini_embedding_dimensions: int = 768

    enable_openrouter: bool = False

    # --- Routing, Resilience & Circuit Breaker ---
    request_timeout_seconds: float = Field(default=30.0, gt=0)
    max_retries: int = Field(default=2, ge=0)
    cb_failure_threshold: int = Field(default=3, ge=1)
    cb_cooldown_seconds: int = Field(default=30, ge=1)
    cb_half_open_max_calls: int = Field(default=1, ge=1)

    # --- Semantic Cache ---
    semantic_cache_enabled: bool = True
    semantic_cache_threshold: float = 0.94
    semantic_cache_ttl_seconds: int = 3600
    semantic_cache_embed_timeout_seconds: float = Field(default=4.0, gt=0)

    # --- Shadow Traffic (G3) ---
    shadow_enabled: bool = False
    shadow_provider: str = ""
    shadow_model: str = ""
    shadow_sample_rate: float = Field(default=0.0, ge=0.0, le=1.0)

    # --- Reference Agent (M8) ---
    gateway_public_url: str = ""
    refund_agent_api_key: str = ""

    # --- Pricing FX ---
    usd_to_inr_rate: float = 84.0

    @property
    def allowed_origin_list(self) -> List[str]:
        origins: List[str] = []
        for raw in (self.cors_origins, self.allowed_origins):
            for item in raw.split(","):
                cleaned = item.strip()
                if cleaned and cleaned not in origins:
                    origins.append(cleaned)
        if "http://localhost:3000" not in origins and self.app_env == "development":
            origins.append("http://localhost:3000")
        return origins

    def active_providers(self) -> List[str]:
        """Return ordered list of active, configured provider names.

        Unconfigured or disabled providers are never exposed in /api/eval/providers.
        """
        providers: List[str] = []
        if self.groq_api_key.strip():
            providers.append("groq")
        if self.gemini_api_key.strip():
            providers.append("gemini")
        return providers


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
