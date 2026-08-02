from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Ollama
    ollama_base_url: str = "http://localhost:11434"
    embed_model: str = "bge-m3"
    embed_dim: int = 1024
    # On an 8GB GPU (Windows WDDM reserves ~20%), only ~4.3GB is usable for
    # weights. qwen2.5:7b (~4.7GB q4) doesn't fully fit, so it partially offloads
    # to CPU — slower than 3b but markedly more reliable (3b fell into context
    # repetition loops and denied facts that were in context). `keep_alive=0` on
    # the embedder (retrieve()) frees its VRAM before the LLM loads, helping 7b fit
    # as much as possible. Drop back to qwen2.5:3b if the latency is unacceptable;
    # qwen2.5:14b only on a larger GPU.
    llm_model: str = "qwen2.5:7b"
    # Context window. qwen2.5:7b supports up to 32768 natively; 8192 is the safe
    # value on the 8GB GPU — the KV cache is allocated for the full num_ctx up
    # front (~57KB/token → ~470MB at 8192, only ~0.25GB more than 4096), leaving
    # headroom for conversation history without OOM. Raise via LLM_NUM_CTX on a
    # bigger GPU / smaller model.
    llm_num_ctx: int = 8192
    # Tokens reserved for the generated answer when budgeting how much chat history
    # fits in the prompt (see app/rag/prompt.py). Subtracted from the window so a
    # long answer can't be front-truncated into dropping the citation rules.
    answer_reserve_tokens: int = 1024
    # Hard cap on generated answer length (Ollama `num_predict`). Bounds the
    # streaming answer so a degenerate repetition loop — a local 7B model
    # partially offloaded to CPU can fall into one, and `repeat_penalty` only
    # curbs *verbatim* repeats, not paraphrased wandering — terminates instead of
    # generating until `num_ctx` is exhausted. Kept ≤ answer_reserve_tokens so a
    # full-length answer still fits the headroom reserved in build_messages().
    answer_max_tokens: int = 1024
    # Secondary, cheap cap on how many prior turns to consider — the real bound is
    # the num_ctx-derived char budget in build_messages(). Keeps pathological chats
    # from doing needless work.
    chat_history_messages: int = 12
    # 1.1 is Ollama's (weak) default; 1.3 reins in repetition loops without hurting
    # fluency or limiting answer length.
    llm_repeat_penalty: float = 1.3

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
    # Stable sentinel user for login-free dev so private collections have a
    # consistent owner (the JWT `sub` provides this when auth is on).
    dev_user_id: str = "00000000-0000-0000-0000-0000000000d0"
    supabase_jwt_secret: str = ""
    auth_required: bool = False

    # Ingestion / chunking
    # `flat` is the original behaviour: one window sequence over the whole
    # document, chunks carrying only a page and a char range. `hierarchical`
    # parses the document into a section tree first (H1>H2>H3, see
    # app/ingestion/sections.py) and chunks each section independently, so a chunk
    # never spans a heading and every chunk knows its chapter. Both keep
    # `content == extracted_text[char_start:char_end]` byte-exact, so citation
    # highlighting is identical either way. Switching strategies requires a
    # re-ingest (`python -m scripts.reingest_all --all`) to take effect on
    # existing documents.
    chunk_strategy: str = "hierarchical"  # flat | hierarchical
    # Hierarchical child size. Smaller than the flat path's 900 on purpose: a
    # section already bounds the topic, so a tighter child embeds more sharply
    # (a 900-char vector is a blurry average of several ideas), and the synthesis
    # context is restored at query time by expanding to the section. Overlap is
    # held at ~17% of size, matching the flat path.
    chunk_size: int = 600
    chunk_overlap: int = 100
    # Section-tree depth cap. PDFs get noisy past three heading levels, and an H4
    # is better treated as body text of its H3 than as its own section.
    hierarchy_max_depth: int = 3
    # Prepend the section breadcrumb ("file > Benefits > Leave") to the text that
    # gets **embedded**, while storing `content` unchanged. Zero LLM cost, and it
    # fixes the orphaned-chunk failure ("up to 12 weeks" with no signal about what
    # is 12 weeks) that per-chunk LLM context generation also targets — at none of
    # its ingestion cost. Toggling this changes the vector space, so it needs a
    # full re-embed to take effect.
    embed_breadcrumb: bool = True

    # Retrieval
    top_k: int = 6
    # Candidates fetched by each retrieval arm (vector, keyword) before fusion and
    # reranking. Wider than `top_k` because recall at this stage is cheap and
    # unrecoverable later — a chunk not fetched here can never be cited. Anthropic's
    # contextual-retrieval work measured top-20 beating both 10 and 5.
    retrieval_candidates: int = 20
    # Small-to-big: hand the LLM the *section* a retrieved chunk sits in rather
    # than the bare chunk, so it sees the surrounding argument. The citation still
    # points at the original chunk range, so highlights stay exactly as precise —
    # this is the one property that separates this from textbook auto-merging
    # retrieval, which replaces the cited node with its parent and turns every
    # highlight into a page-sized blob. Requires `chunk_strategy=hierarchical`
    # (chunks need a section); a no-op otherwise.
    expand_to_section: bool = True
    # Hard cap on one expanded passage. The ratio rule alone ("these chunks share
    # a section, merge them") has no notion of "this section is 4000 chars and I
    # have 6k of budget" — this is that missing cap. ~450 tokens.
    expand_max_chars: int = 1800
    # Ceiling on the whole context block. 8192 window - 1024 answer reserve -
    # system prompt leaves ~6900 tokens; 6000 chars (~1500 tokens) keeps ample
    # room for chat history, and a 7B answers 6 focused passages better than 6
    # sprawling ones ("lost in the middle" hits small models hardest).
    context_max_chars: int = 6000
    # Drop retrieved chunks whose cosine similarity to the question is below this
    # floor, so the LLM is never handed (and never cites) off-topic passages. If
    # nothing clears the floor the model declines instead of citing a weak chunk.
    # Observed bge-m3 cosine for *relevant* content on real docs clusters ~0.37-0.47,
    # so this floor is intentionally low — 0.4 was high enough to drop legitimate
    # chunks. Keyword (hybrid) hits bypass it. Still worth tuning against a known
    # off-topic query on your own corpus.
    retrieval_min_score: float = 0.3
    # Hybrid retrieval: run a lexical (full-text) search alongside the vector
    # search and fuse them (RRF). Surfaces exact-token facts (phone, email, names,
    # dates) that embed poorly; keyword hits bypass `retrieval_min_score`. Requires
    # the `content_tsv` index (migration 0006_hybrid_search.sql).
    hybrid_search: bool = True

    # Reranker (optional) — off by default. When enabled, retrieval fetches a wider
    # candidate set (`rerank_candidates`) and reorders it with a cross-encoder before
    # keeping the top `top_k`. Any rerank error falls back to vector order (see
    # app/rag/rerank.py) — it never fails a query.
    #
    # `rerank_backend` picks the implementation:
    #   - `cohere` (default): Cohere Rerank over httpx — cloud, needs `cohere_api_key`.
    #   - `local`: a local multilingual cross-encoder (`rerank_local_model`) via
    #     sentence-transformers — fully local, no key. Its deps (torch) are NOT in the
    #     base install; `pip install -r requirements-rerank.txt` first. A missing dep
    #     degrades gracefully to vector order. Multilingual model (bge-reranker-v2-m3)
    #     because retrieval supports Cyrillic/Bulgarian. CPU by default so it never
    #     contends with the embedder/LLM for the 8 GB GPU (a few seconds/query).
    rerank_enabled: bool = False
    rerank_backend: str = "cohere"  # cohere | local
    rerank_candidates: int = 24
    # Cohere backend
    cohere_api_key: str = ""
    cohere_rerank_model: str = "rerank-v4.0-pro"
    # Local backend
    rerank_local_model: str = "BAAI/bge-reranker-v2-m3"
    rerank_device: str = "cpu"  # cpu | cuda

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

    # Document summaries — a post-ingest LLM step generates a short summary + 3
    # starter questions per document (app/rag/summary.py), shown in the viewer.
    # On by default; set false on constrained setups to skip the extra LLM load
    # per upload (the embedder is unloaded first so the summary call fits the GPU).
    summary_enabled: bool = True


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
