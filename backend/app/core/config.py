from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Ollama
    ollama_base_url: str = "http://localhost:11434"
    embed_model: str = "bge-m3"
    embed_dim: int = 1024
    # On an 8GB GPU (Windows WDDM reserves ~20%), only ~4.3GB is usable for
    # weights, so 7b/14b won't hold alongside the embedder. qwen2.5:3b fits with
    # room to spare. Bump to qwen2.5:7b / qwen2.5:14b on a larger GPU.
    llm_model: str = "qwen2.5:3b"
    # Cap context so the KV cache stays small; our prompts are well under this.
    llm_num_ctx: int = 4096

    # Database
    # The app connects as the limited `app_user` role (created in 0002_rls.sql),
    # NOT the `postgres` superuser — RLS is bypassed for superusers/table owners,
    # so connecting as a superuser would silently disable tenant isolation.
    database_url: str = "postgresql://app_user:app_user@127.0.0.1:54322/postgres"
    # Superuser DSN, used only by migrations/tooling and the RLS test fixtures
    # (which must seed cross-tenant rows that bypass RLS). The running app never
    # uses this.
    admin_database_url: str = "postgresql://postgres:postgres@127.0.0.1:54322/postgres"

    # Auth
    # When `auth_required` is true the JWT is mandatory: a request without a valid
    # Supabase token carrying `app_metadata.org_id` is rejected (no dev fallback).
    # When false (local dev default) an unauthenticated request resolves to
    # `dev_org_id` so the stack runs login-free.
    dev_org_id: str = "00000000-0000-0000-0000-000000000001"
    supabase_jwt_secret: str = ""
    auth_required: bool = False

    # Retrieval
    top_k: int = 6

    # Reranker (optional, cloud) — off by default so the stack stays fully local.
    # When enabled (and a key is set), retrieval fetches a wider candidate set and
    # reorders it with Cohere Rerank before keeping the top `top_k`. Any Cohere
    # error falls back to vector order (see app/rag/rerank.py) — it never fails a
    # query. `cohere_rerank_model` is configurable because model access varies by
    # account tier.
    rerank_enabled: bool = False
    cohere_api_key: str = ""
    cohere_rerank_model: str = "rerank-v4.0-pro"
    rerank_candidates: int = 24

    # Storage
    # `local` keeps Phase 1 on-disk behaviour (and the plain-pgvector
    # docker-compose path); `supabase` uploads to Supabase Storage over its REST
    # API. See app/core/storage.py.
    storage_backend: str = "local"  # local | supabase
    storage_dir: str = "./_storage"
    storage_bucket: str = "documents"

    # Supabase (Storage REST API + Auth). `supabase_url` is the API gateway
    # (default local Supabase). The service-role key is used only by the backend
    # to read/write Storage objects and never reaches the browser.
    supabase_url: str = "http://127.0.0.1:54321"
    supabase_service_role_key: str = ""

    # Queue (Phase 2 worker) — Redis backing the ARQ ingestion worker.
    redis_url: str = "redis://localhost:6379"


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
