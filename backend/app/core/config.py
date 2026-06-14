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

    # Auth (Phase 1 dev fallback)
    dev_org_id: str = "00000000-0000-0000-0000-000000000001"
    supabase_jwt_secret: str = ""

    # Retrieval
    top_k: int = 6

    # Storage
    storage_dir: str = "./_storage"

    # Queue (Phase 2 worker) — Redis backing the ARQ ingestion worker.
    redis_url: str = "redis://localhost:6379"


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
