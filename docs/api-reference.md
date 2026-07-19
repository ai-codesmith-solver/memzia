# API Reference

Full signatures for the `Memzia` engine, the storage contract, the provider
interfaces, and the CLI. For narrative explanation see
[`PROJECT_REPORT.md`](PROJECT_REPORT.md) and [`architecture.md`](architecture.md).

## `class Memzia`

```python
Memzia(
    llm_api_key: str | None = None,
    db_path: str = "./memzia.db",
    llm_model: str = "gpt-4o-mini",
    store: BaseStore | None = None,
    embedder: EmbeddingProvider | None = None,
    classifier: Classifier | None = None,
    enricher: Enricher | None = None,
    candidate_limit: int = 5,
)
```

- `llm_api_key` — OpenAI key. May be `None` when injected providers are supplied
  (tests) or only keyless commands are used; real providers fall back to
  `OPENAI_API_KEY`.
- `store` — a `BaseStore`; defaults to `SQLiteStore(db_path)`.
- `embedder` / `classifier` / `enricher` — injectable dependencies; default to
  lazy OpenAI-backed implementations.
- `candidate_limit` — how many active neighbours `remember()` classifies against.

### Methods

```python
remember(content: str, user_id: str, session_id: str | None = None) -> dict
```
Classifies `content` against active neighbours and supersedes what it
contradicts/updates. Returns
`{id, status, superseded: list[str], relationship, relationships}`.

```python
recall(query: str, user_id: str, top_k: int = 5) -> list[dict]
```
Returns up to `top_k` **active** memories by similarity, each
`{id, content, created_at, score}`. Superseded/tombstoned never appear.

```python
improve(user_id: str, session_id: str | None = None) -> dict
```
Batch enrichment over active memory. Returns
`{input_count, merged, derived, bridged, rejected}`. A derived/merged memory
requires 2+ distinct active sources; single-source proposals appear in
`rejected`. If `session_id` is given, active session memories are bridged to
permanent scope (their ids appear in `bridged`).

```python
forget(user_id: str, memory_id: str | None = None,
       query: str | None = None, reason: str = "user requested") -> dict
```
Tombstones a memory by exact `memory_id` or best active match for `query`.
Returns `{id, status: "tombstoned", reason}`. Raises `ValueError` if neither
target is given or nothing matches. No LLM is invoked.

```python
forget_by_description(description: str, user_id: str,
                      reason: str = "user requested", max_candidates: int = 25) -> dict
```
Conversational counterpart to `forget()`. Recalls the active candidates, uses the
LLM to pick *which* record the `description` refers to, then calls the
**mechanical, LLM-free** `forget(memory_id=…)`. The LLM only chooses the target,
never whether to comply. Fails safe: if the request is ambiguous or nothing
matches, forgets nothing. Returns
`{status: "tombstoned" | "no_match", id, content, reason, candidates_considered}`.
The target-selection step is `Memzia._select_forget_target(description, candidates)`
(overridable/mocked in tests).

```python
compose(query: str, user_id: str, recalled: list[dict] | None = None) -> str
```
Recency-aware answer built from recalled (active-only) memory. Recalls first if
`recalled` is omitted. Requires an API key.

```python
lint(user_id: str) -> dict
```
Read-only audit. Returns
`{user_id, orphans, stale_pairs_found, tombstone_violations, notes, clean}`.
Never mutates.

```python
inspect(user_id: str) -> list[dict]
```
Returns ALL records for a user, every status — backs the `inspect` CLI.

## `class BaseStore` (abstract)

```python
add(record: dict) -> str
get_active_by_subject(user_id: str, subject_tag: str | None,
                      embedding: np.ndarray, limit: int) -> list[dict]
query_active(user_id: str, embedding: np.ndarray, top_k: int) -> list[dict]
get_all_active(user_id: str, session_id: str | None = None) -> list[dict]
mark_superseded(memory_id: str, superseded_by: str) -> None
mark_tombstoned(memory_id: str, reason: str) -> None
promote_session_to_permanent(user_id: str, session_id: str) -> list[str]
get_by_id(memory_id: str) -> dict | None
list_all(user_id: str) -> list[dict]
```

The active-returning methods (`get_active_by_subject`, `query_active`,
`get_all_active`) MUST filter `status = 'active'` in their query. `get_by_id` and
`list_all` return every status (for `inspect`/`lint`). v1 ships `SQLiteStore`;
`PostgresStore` (below) is the first alternate backend.

## `class PostgresStore` (optional — `pip install "memzia[postgres]"`)

```python
PostgresStore(
    dsn: str,
    embedding_dim: int = 1536,   # must match your EmbeddingProvider's output
    min_size: int = 1,           # connection pool bounds
    max_size: int = 10,
)
```

A `BaseStore` implementation on PostgreSQL + [pgvector](https://github.com/pgvector/pgvector),
using a real connection pool (`psycopg_pool.ConnectionPool`) rather than a
single lock-guarded connection — safe for concurrent threads/processes.
Creates its schema (and the `vector` extension, if permitted) automatically on
first connect; raises a clear `RuntimeError` if it lacks permission to create
the extension, with the exact SQL to run yourself. Import raises a clear
`ImportError` if the `postgres` extra is not installed.

```python
from memzia import Memzia
from memzia.store.postgres_store import PostgresStore

store = PostgresStore("postgresql://user:pass@host/dbname?sslmode=require")
memzia = Memzia(llm_api_key="sk-...", store=store)
```

## Provider interfaces

```python
class EmbeddingProvider:      # embeddings.py
    def embed(self, text: str) -> np.ndarray: ...
    def embed_batch(self, texts: list[str]) -> list[np.ndarray]: ...

class Classifier:             # classify.py
    def classify_relationship(self, new_content: str, existing_content: str) -> str
    # returns one of: "contradicts" | "updates" | "extends" | "unrelated"

class Enricher:               # enrich.py
    def enrich(self, memories: list[dict]) -> EnrichmentProposal
```

Default implementations: `OpenAIEmbedder` (`text-embedding-3-small`),
`OpenAIClassifier` and `OpenAIEnricher` (`gpt-4o-mini`).

## CLI

```
memzia [--db PATH_OR_DSN] <command> ...

remember "<content>" --user <id> [--session <id>]
recall   "<query>"   --user <id> [--top-k N]
improve              --user <id> [--session <id>]
forget               --user <id> (--id <memory_id> | --query "<text>") [--reason "<text>"]
inspect              --user <id>
lint                 --user <id>
```

- `--db` accepts a SQLite file path (default) or a Postgres DSN
  (`postgres://...` / `postgresql://...`) — every command transparently uses
  `PostgresStore` instead when given one (requires
  `pip install "memzia[postgres]"`).
- `inspect` and structural `lint` need no API key.
- `remember/recall/improve/forget` require `OPENAI_API_KEY`.
- `lint` exits non-zero **only** on a tombstone-guarantee violation.
