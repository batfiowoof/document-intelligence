# Hierarchical RAG — a single point of information for every department

> **Diagram:** `docs/diagrams/hierarchical-rag.excalidraw` — open it at
> [excalidraw.com](https://excalidraw.com) (File → Open) to edit.

## The problem

Flat RAG chops a document into a list of fixed-size windows. Each window knows
its page and nothing else. Ask a 200-page HR handbook a question and you get back
a passage that says:

> Eligible employees may take up to 12 weeks of paid leave.

Twelve weeks of *what*? For *whom*? That text is retrieved on the strength of the
words in it alone, and it arrives at the model with no idea which chapter it came
from. Two concrete failures follow:

1. **Orphaned chunks embed badly.** The vector for that sentence carries no
   signal tying it to *parental leave*, or to *HR*. It loses retrieval races to
   chunks that merely repeat the question's vocabulary.
2. **The model can't tell near-identical policies apart.** HR's "approval is
   required from your manager" and Finance's "approval is required from a
   director" are one embedding-distance apart. In a single-point-of-information
   system spanning four departments, that ambiguity is the whole problem.

## The shape of the fix

Parse each document into a **chapter tree** first, then chunk *inside* each
section. Every chunk gains a parent chain, and every child inherits its parents'
breadcrumb.

```mermaid
graph TD
    D["Employee-Handbook.md<br/><i>synthetic root, level 0</i>"]
    H1["Employee Handbook<br/><i>level 1</i>"]
    L["Leave and Time Off<br/><i>level 2</i>"]
    W["Working Arrangements<br/><i>level 2</i>"]
    A["Annual Leave<br/><i>level 3</i>"]
    P["Parental Leave<br/><i>level 3</i>"]
    S["Sick Leave<br/><i>level 3</i>"]
    C1["chunk · 600 chars"]
    C2["chunk · 600 chars"]

    D --> H1
    H1 --> L
    H1 --> W
    L --> A
    L --> P
    L --> S
    P --> C1
    P --> C2
```

A chunk under *Parental Leave* now carries the path
`Employee-Handbook.md › Employee Handbook › Leave and Time Off › Parental Leave`.

## Three things the hierarchy is used for

### 1. Breadcrumb-prefixed embedding (fixes orphaned chunks)

The text that gets **embedded** is the breadcrumb plus the chunk. The text that
gets **stored** is the chunk alone.

```
embedded (vector input only)          stored in chunks.content
─────────────────────────────         ────────────────────────────
Employee-Handbook.md ›                Eligible employees may take
  Employee Handbook ›                 up to 12 weeks of paid
  Leave and Time Off ›                parental leave.
  Parental Leave

Eligible employees may take
up to 12 weeks of paid
parental leave.
```

This is the deterministic, zero-cost stand-in for Anthropic's
[Contextual Retrieval](https://www.anthropic.com/engineering/contextual-retrieval),
which generates a per-chunk context blurb with an LLM. That technique reports a
35–49% reduction in retrieval failures, but it costs one generation call *per
chunk* — roughly 8–12 minutes per 50-page document on a local 7B, on the same GPU
the query path needs. The breadcrumb captures the main win (a chunk that knows
what it's about) for the price of a string concatenation.

**Why the prefix must not go into `content`:** see [the invariant](#the-invariant).

### 2. Small-to-big expansion (fixes context starvation)

Retrieval and synthesis want opposite things. Retrieval wants **small** chunks —
a 600-char vector is a sharp point, a 1800-char one is a blurry average of
several ideas. Synthesis wants **large** ones — the model needs the surrounding
argument, not a window that starts mid-thought.

So: search small children, hand the LLM the **enclosing section**.

```mermaid
sequenceDiagram
    participant U as User
    participant R as Retrieval
    participant DB as Postgres + pgvector
    participant E as expand.py
    participant L as LLM (qwen2.5)

    U->>R: "How much parental leave do I get?"
    R->>DB: vector + keyword search over 600-char children
    DB-->>R: 20 candidates (with section bounds)
    R->>R: RRF fuse → rerank → top 6
    R->>E: chunks + their section ranges
    E->>DB: documents.extracted_text
    E-->>L: passages expanded to section bounds (≤1800 chars each)
    L-->>U: streamed answer with [n] markers
    Note over U,L: [n] still resolves to the CHILD range → precise highlight
```

The "parent" is not a stored row. It is a **slice of `documents.extracted_text`
computed at prompt-build time**. The full document already sits in Postgres next
to the vectors, so there is no parent table, no duplicated embeddings, and no
extra ingestion cost.

**The merge rule**, with the cap the standard implementations omit:

| Condition | Result |
|---|---|
| ≥2 retrieved chunks share a section **and** the section ≤ 1800 chars | one passage: the whole section |
| section ≤ 1800 chars | that chunk's whole section |
| section > 1800 chars | widen the chunk toward the section bounds, capped at 1800, snapped to paragraph edges |
| running total > 6000 chars | stop; drop the weakest tail |

LlamaIndex's `AutoMergingRetriever` merges on the ratio rule alone
(`simple_ratio_thresh=0.5`) with **no absolute token cap** — which is how
auto-merging cascades into handing the model an entire chapter. On a 7B at
`num_ctx=8192`, burying the evidence in the middle of a huge passage costs more
accuracy than the added context buys ("lost in the middle" hits small models
hardest). Hence the cap.

### 3. Navigation and provenance (the demo)

The chapter tree is a first-class UI object: an outline in the source viewer that
expands to and highlights the section a citation came from, and a breadcrumb on
every source in the answer footer.

```
┌─ Answer ─────────────────────────────────┐  ┌─ Outline ──────────────────┐
│ Eligible employees may take up to 12     │  │ ▾ Employee Handbook        │
│ weeks of paid parental leave [1], with   │  │   ▾ Leave and Time Off     │
│ 30 days' notice where practical [1].     │  │       Annual Leave         │
│                                          │  │       Parental Leave  ◀━━━ │
│ SOURCES                                  │  │       Sick Leave           │
│ [1] Employee-Handbook.md › Employee      │  │   ▸ Working Arrangements   │
│     Handbook › Leave and Time Off ›      │  │   ▸ Performance            │
│     Parental Leave · p. 1                │  └────────────────────────────┘
└──────────────────────────────────────────┘
```

## The invariant

Everything above is constrained by one property of this codebase:

```
chunks.content == documents.extracted_text[char_start:char_end]   # byte-exact
```

A citation here **is** a highlight. The model emits only `[n]`; the frontend
resolves that marker to the cited chunk's char range and draws a box around the
exact source passage (`app/rag/highlight.py` narrows *within* `content` and adds
the offset; `_bbox_for_range` maps the same range onto PDF spans).

That is why this design departs from the textbook one in a specific way:

| Standard technique | What it does | Why not here |
|---|---|---|
| **Parent-document retrieval / auto-merging** | Replaces the retrieved child with its parent as the returned node | The cited node's char range becomes the union of its children — every highlight turns into a page-sized blob. **We expand the passage, not the citation.** |
| **Contextual Retrieval (per chunk)** | Prepends LLM-generated context to the chunk text | Fine — but only into the *embedded* text. Written into `content` it shifts every stored offset. Also 8–12 min/document locally. |
| **RAPTOR** | Clusters chunks and stores LLM summaries as new retrievable nodes | A summary node has **no faithful char range at all** — a cited summary cannot be highlighted. Plus 1–3 h of local GPU per corpus, and recursive summarization is known to amplify hallucination. |
| **Late chunking** | Embeds the whole document, mean-pools token embeddings per chunk span | Best cost/quality in the literature, but structurally unavailable: it needs token-level embeddings, and Ollama's `/api/embed` returns only the pooled vector. **The top future upgrade** if the embedder moves off Ollama. |

Both chunk strategies keep the invariant, and it is asserted directly in
`backend/tests/test_chunker.py`. `backend/tests/test_expand.py` asserts that
expansion never mutates `char_start`, `char_end`, `page`, or `bbox`.

## Departments

Departments are **collections** — the existing concept, not a new one. It is
already org-scoped, RLS-protected, visibility-gated, and wired into
`search_chunks(collection_id=...)`.

```
org
└── collections            ← the department boundary (RLS + visibility)
     ├── HR
     │    └── Employee-Handbook.md
     │         └── sections (the chapter tree)
     │              └── chunks (600 chars, breadcrumb-embedded)
     ├── Finance
     ├── Engineering
     └── Legal
```

Isolation is enforced by Postgres RLS (`app.org_id` GUC + `org_isolation`
policies), not by a `WHERE` clause. Scoping a query to Finance is a pre-filter on
the ANN search — pgvector does genuine pre-filtering, which is the strongest
argument for keeping the vectors in Postgres rather than a dedicated vector DB.

Seed the demo with:

```powershell
cd backend; .venv\Scripts\python.exe -m scripts.seed_demo
```

The four seeded documents deliberately repeat wording across departments
("approval", "eligibility", "retention") so the breadcrumb does observable work.

## Schema

`supabase/migrations/0013_hierarchical_sections.sql`

```sql
sections
  id, document_id, org_id
  parent_id    -- adjacency list; NULL only for the synthetic root
  level        -- 0 = synthetic document root, 1..3 = H1..H3
  ordinal      -- document order; parents always precede children
  title, path  -- path = 'Handbook › Benefits › Leave' (denormalized breadcrumb)
  page, char_start, char_end   -- same coordinate space as chunks

chunks.section_id  -- NULLABLE, ON DELETE SET NULL
```

**Adjacency list + denormalized path, not `ltree`.** Depth is capped at 3, so
ancestor queries never need a recursive CTE: one join gets the parent, and `path`
covers display, prefix filtering, and the embedding prefix. `ltree`'s GiST index
buys nothing at this depth and makes subtree moves rewrite every descendant.

`section_id` is nullable so documents ingested before this migration — and every
document under `CHUNK_STRATEGY=flat` — keep working. Every read path `LEFT JOIN`s
sections: a missing section degrades to "no breadcrumb", never to "no result".

## Heading detection

| Source | Method | Reliability |
|---|---|---|
| Markdown | ATX `#` regex, code fences skipped | exact — the markers are in the text |
| DOCX | `paragraph.style.name` → `Heading 1..3`, falling back to `style_id` for localized Word | exact |
| PDF **with** an outline | `doc.get_toc()`, titles located by whitespace-insensitive match | near-exact |
| PDF **without** an outline | font-size/weight heuristic | **heuristic — the weak link** |
| XLSX / PPTX | one level-1 heading per sheet/slide | exact |
| HTML | *not yet* — `get_text()` flattens and loses offsets | falls back to the synthetic root |

The font heuristic is deliberately conservative, because a *wrong* heading is
worse than none — it gets embedded. It requires the line to be short (≤120
chars), not sentence-like, and either >1.15× the character-weighted modal font
size or bold at body size; it collapses candidates into **at most three** levels;
and section numbering (`4.2.1`) overrides the font-derived depth, being immune to
font noise. A document where nothing stands out yields **no** headings and falls
back to a single root section.

## Configuration

All in `backend/app/core/config.py`, overridable by env var.

| Setting | Default | Notes |
|---|---|---|
| `CHUNK_STRATEGY` | `hierarchical` | `flat` restores the original behaviour — the A/B switch |
| `CHUNK_SIZE` / `CHUNK_OVERLAP` | `600` / `100` | hierarchical only; flat stays at 900/150 |
| `HIERARCHY_MAX_DEPTH` | `3` | deeper headings fold into their parent |
| `EMBED_BREADCRUMB` | `true` | **changes the vector space — needs a full re-embed** |
| `RETRIEVAL_CANDIDATES` | `20` | per arm, before fusion; Anthropic measured 20 > 10 > 5 |
| `EXPAND_TO_SECTION` | `true` | the small-to-big step |
| `EXPAND_MAX_CHARS` | `1800` | per-passage cap (~450 tokens) |
| `CONTEXT_MAX_CHARS` | `6000` | whole context block (~1500 tokens) |

Budget check: 6 × 1800 chars ≈ 2,700 tokens against `llm_num_ctx=8192` − 1024
answer reserve − ~250 system ≈ 6,900 available. Comfortable, with room for chat
history.

## Switching strategies

Both settings that affect the vectors require a re-ingest to take effect on
existing documents:

```powershell
# stack up: DB + Redis + worker + Ollama
cd backend; .venv\Scripts\python.exe -m scripts.reingest_all --all
```

## Caveats

- **Heading detection on outline-less PDFs is the weak link.** Verify the
  breadcrumbs on your own corpus before trusting them; a confidently mislabelled
  section is worse than an unlabelled one.
- **Benchmarks under-report chunking effects.** HiCBench's founding observation
  is that standard RAG benchmarks can't detect chunking differences because most
  answers sit inside a single chunk. Treat published "+X% from chunking" numbers,
  including the ones cited here, as directional — and build an eval set on your
  own corpus before tuning.
- **Expansion trades precision for context.** More text per passage means more
  for a 7B to get lost in. If answers start drifting, lower `EXPAND_MAX_CHARS`
  before anything else.
- **HTML has no heading extraction yet** — it falls back to a single root
  section, which is correct but structureless.

## Where things live

| Path | What |
|---|---|
| `backend/app/ingestion/headings.py` | heading detection per format |
| `backend/app/ingestion/sections.py` | heading list → nested section tree |
| `backend/app/ingestion/chunker.py` | `chunk_hierarchical` + breadcrumb `embed_text` |
| `backend/app/rag/expand.py` | small-to-big expansion + merge rule |
| `backend/app/db/queries.py` | `insert_sections`, `list_sections`, section-aware chunk reads |
| `backend/app/api/documents.py` | `GET /documents/{id}/outline` |
| `frontend/app/components/Outline.tsx` | the outline tree |
| `supabase/migrations/0013_hierarchical_sections.sql` | schema + RLS |
| `backend/scripts/seed_demo.py` | the four-department demo corpus |

## References

- [Contextual Retrieval](https://www.anthropic.com/engineering/contextual-retrieval) — Anthropic, 2024
- [RAPTOR](https://arxiv.org/abs/2401.18059) — Sarthi et al., ICLR 2024
- [HiChunk / HiCBench](https://arxiv.org/abs/2509.11552) — 2025
- [Late Chunking](https://arxiv.org/abs/2409.04701) — Günther et al.
- [LlamaIndex AutoMergingRetriever](https://developers.llamaindex.ai/python/examples/retrievers/auto_merging_retriever/)
- [LangChain ParentDocumentRetriever](https://python.langchain.com/v0.2/docs/how_to/parent_document_retriever/)
- [unstructured.io `chunk_by_title`](https://docs.unstructured.io/open-source/core-functionality/chunking)
