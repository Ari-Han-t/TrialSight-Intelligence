"""Application settings, loaded from environment variables / backend/.env."""

from __future__ import annotations

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

MB = 1024 * 1024


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", case_sensitive=False, extra="ignore"
    )

    app_name: str = "TrialSight"
    app_env: str = "development"  # development | production | test
    log_level: str = "INFO"

    # --- database -----------------------------------------------------------------
    database_url: str = "postgresql://postgres:postgres@localhost:5432/trialsight"
    db_pool_size: int = 3  # Neon's pooler multiplexes; keep the client pool small
    db_max_overflow: int = 2

    # --- auth ---------------------------------------------------------------------
    secret_key: str = Field(default="dev-insecure-change-me")
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 60 * 24

    # --- LLM providers (keys optional; a provider without a key is skipped) ---------
    groq_api_key: str | None = None
    gemini_api_key: str | None = None
    openrouter_api_key: str | None = None
    voyage_api_key: str | None = None

    # Ordered fallbacks per role, as comma-separated "provider:model" entries.
    # Routing: small/high-volume roles (claim verification, extraction field groups, query rewrite) go to Groq first, which has
    # generous limits; big roles (the agent's tool-calling loop, answer synthesis, risk-of-bias judgements, reports) go to the
    # best free OpenRouter model first (tight daily cap, ~50 requests/day without credits) and fall back to Groq gpt-oss-120b,
    # then Gemini. An empty llm_reasoning_chain means the default built from OPENROUTER_REASONING_MODEL.
    openrouter_reasoning_model: str = "nvidia/nemotron-3-ultra-550b-a55b:free"  # a free model that lists tool support in /api/v1/models
    llm_reasoning_chain: str = ""
    llm_fast_chain: str = (
        "groq:openai/gpt-oss-20b,groq:openai/gpt-oss-120b,gemini:gemini-2.5-flash-lite,openrouter:openrouter/free"
    )
    llm_vision_chain: str = "gemini:gemini-2.5-flash,groq:qwen/qwen3.8-27b,openrouter:openrouter/free"
    llm_speech_chain: str = "groq:whisper-large-v3-turbo"
    llm_timeout_seconds: float = 60.0
    gemini_thinking_headroom: int = 1500  # extra max_tokens for Gemini 2.5, whose hidden thinking tokens count against the limit
    llm_breaker_seconds: int = 60  # skip a provider this long after a rate limit / outage
    # Gemini's free tier may use prompts/outputs to improve Google products. The UI must warn
    # users against uploading confidential documents while this is true.
    llm_free_tier_data_use: bool = True
    describe_figures: bool = False  # vision-describe figures during ingestion

    # --- agent / work products ----------------------------------------------------
    agent_max_steps: int = 6
    agent_token_budget: int = 30000  # input + output tokens across one /ask run (Groq free tier is token-per-minute limited)
    agent_timeout_seconds: float = 180.0
    agent_history_turns: int = 2
    agent_prefetch: bool = True  # search the question before the first model call (saves one model round trip)
    verifier_unsupported_threshold: float = 0.30
    extraction_role: str = "fast"  # model role for evidence-table field extraction
    rob_role: str = "reasoning"  # model role for risk-of-bias judgements
    max_audio_bytes: int = 10 * MB
    work_workers: int = 1

    # --- storage limits -----------------------------------------------------------
    # Neon's free tier is 0.5 GB total. PDFs are stored as bytea; chunks/embeddings/
    # thumbnails add roughly the same again, so 200 MB of PDFs per user is already
    # generous for a demo. Lower it if many users share one free database.
    max_file_bytes: int = 25 * MB
    user_quota_bytes: int = 200 * MB
    max_pages_per_document: int = 300

    # --- ingestion / retrieval ----------------------------------------------------
    ingestion_workers: int = 1
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_dim: int = 384
    embedding_batch_size: int = 4  # ONNX attention memory grows with batch x sequence length: 16 -> 4 cut peak RSS ~200 MB at no speed cost
    rerank_enabled: bool = False
    rerank_backend: str = "auto"  # auto (voyage when VOYAGE_API_KEY is set, else local) | voyage | local (fastembed cross-encoder, ~2 GB RAM)
    rerank_model: str = "Xenova/ms-marco-MiniLM-L-6-v2"
    voyage_rerank_model: str = "rerank-2.5"
    retrieval_depth: int = 8  # candidates per ranker when no reranker is used (30 when reranking)
    rerank_candidates: int = 30
    chunk_target_words: int = 300  # ~400 tokens
    chunk_overlap_words: int = 50

    # --- external sources ---------------------------------------------------------
    http_user_agent: str = "TrialSightBot/2.0 (clinical evidence workbench; research project)"
    http_timeout_seconds: float = 25.0
    http_min_interval_seconds: float = 0.4
    http_cache_ttl_seconds: int = 3600

    # --- rate limits (per user, in-process) ---------------------------------------
    rl_search_per_minute: int = 30
    rl_upload_per_hour: int = 20
    rl_import_per_hour: int = 30
    rl_ask_per_minute: int = 6
    rl_work_per_hour: int = 20  # evidence-table / risk-of-bias / report runs
    rl_transcribe_per_minute: int = 10
    rl_auth_per_minute: int = 10  # per client IP

    frontend_origins: str = "http://localhost:3000,http://localhost:5173"

    # --- Claude integration (MCP + OAuth) -------------------------------------------
    # Public origin of this API as clients reach it (https://api.example.com, no trailing slash). Used for the OAuth issuer, the
    # discovery documents and the WWW-Authenticate challenge. When empty it is derived from the request (Host / X-Forwarded-Proto).
    public_base_url: str = ""
    # Where the OAuth consent page lives (the web app). Defaults to the first entry of FRONTEND_ORIGINS.
    frontend_url: str = ""
    rl_mcp_per_minute: int = 60  # per API key / OAuth grant
    rl_oauth_register_per_hour: int = 20  # per client IP
    rl_oauth_token_per_minute: int = 60  # per client IP
    max_api_keys_per_user: int = 10
    mcp_ask_timeout_seconds: float = 150.0  # the MCP `ask` tool gives up (and cancels the run) after this long

    @property
    def reasoning_chain(self) -> str:
        return self.llm_reasoning_chain or (
            f"openrouter:{self.openrouter_reasoning_model},groq:openai/gpt-oss-120b,gemini:gemini-2.5-flash,"
            "groq:openai/gpt-oss-20b,openrouter:openrouter/free"
        )

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.frontend_origins.split(",") if o.strip()]

    @property
    def consent_base_url(self) -> str:
        return (self.frontend_url or (self.cors_origins[0] if self.cors_origins else "")).rstrip("/")

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    if settings.is_production and settings.secret_key == "dev-insecure-change-me":
        raise RuntimeError("SECRET_KEY must be set in production")
    return settings
