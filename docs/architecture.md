# Architecture

This document explains Memzia's design decisions and invariants in depth. For a
plain-language tour of every file and flow, see
[`PROJECT_REPORT.md`](PROJECT_REPORT.md); for method signatures, see
[`api-reference.md`](api-reference.md).

## Design premise

Memzia treats **lifecycle correctness** as the product. Storage and retrieval are
solved problems; what the category gets wrong is retiring facts. Every design
choice below is downstream of a single requirement:

> A superseded or forgotten fact must never influence future output.

## The ledger

All state lives in one append-only-in-spirit table, `memories`. A record's
`status` is the source of truth:

- `active` — current and retrievable.
- `superseded` — replaced by a newer fact; carries `superseded_by` → the newer id.
- `tombstoned` — explicitly forgotten; carries `tombstoned_at` and
  `tombstone_reason`.

Transitions are one-way (`ledger.py` encodes the vocabulary and the rule that
`contradicts`/`updates` are the superseding relationships). Records are never
row-deleted, which keeps the ledger fully auditable.

## The invariant, in two layers

The central invariant is enforced at two independent levels:

1. **SQL layer** (`store/sqlite_store.py`): `query_active`,
   `get_active_by_subject`, and `get_all_active` all include
   `WHERE status = 'active'` in the SQL text. The store has **no** Python-side
   status filter, by design — so a store-level test that inserts a superseded row
   and calls `query_active` directly will fail if the clause is ever removed.
2. **Application layer** (`core.recall`): re-filters results to `active` in Python
   before returning them to the caller.

Both must exist. This is the boundary where every competitor tool leaked.

## Component boundaries

```
core.Memzia
 ├── embeddings.EmbeddingProvider   (OpenAIEmbedder | injected fake)
 ├── classify.Classifier            (OpenAIClassifier | injected fake)
 ├── enrich.Enricher                (OpenAIEnricher | injected fake)
 ├── compose.compose_answer         (pure fn; takes a client)
 ├── lint.lint_ledger               (read-only; pure fn over a store)
 └── store.BaseStore                (SQLiteStore in v1)
```

The engine depends on **abstractions**, not concretions. The three LLM concerns
(embed, classify, enrich) are separate injectable interfaces so they can be
mocked independently and swapped without touching `core`. Their default OpenAI
clients are constructed **lazily**, so a `Memzia` can be built for keyless
operations (`inspect`, structural `lint`) with no API key present.

## Why `remember()` stores before superseding

`remember()` inserts the new `active` record first, then marks contradicting
candidates `superseded` with `superseded_by` pointing at the new record. Doing it
in this order means a mid-operation failure can never leave a `superseded_by`
pointing at a record that was never created — the ledger stays consistent.

## Why `forget()` has no LLM

Competitor tools that "forgot conversationally" failed because an LLM mediated
compliance. Memzia's `forget()` resolves a target (by id, or by best active
embedding match for a query) and flips status to `tombstoned` unconditionally.
The same `status = 'active'` filter that powers recall makes the record
invisible. There is no model in the path that could decline.

## Conversational forget — `forget_by_description()` vs `forget()`

`forget()` above is the mechanical primitive: given a `memory_id` (or a single
best embedding match for a `query`), it tombstones **unconditionally**. That
"unconditional once the target is found" guarantee is exact and lives entirely in
`forget()`.

`forget_by_description(description, user_id)` is a **distinct, higher-level,
LLM-assisted** method for natural-language requests ("we're not doing that
anymore, forget it"). It is deliberately *not* the same as `forget()`:

1. It gathers the active candidates (`get_all_active`, or an embedding top-K when
   the set is large).
2. It calls `_select_forget_target()` — a single LLM step — to choose *which*
   candidate index the user means, **or `-1`** if the request is genuinely
   ambiguous / nothing clearly matches.
3. Only on a confident match does it call the mechanical `forget(memory_id=…)`.
   On `-1` it returns `status='no_match'` and **forgets nothing**.

So there are two independent decision layers, and the guarantee boundary between
them is the important part:

- The **confidence/ambiguity gate lives in `forget_by_description`**, not in
  `forget()`. When `forget_by_description` declines, the mechanical `forget()` is
  never reached — this is *not* an "unconditional forget that decided not to
  fire," it is a targeting step that chose no target.
- The LLM here only decides **which** record is meant. It never decides
  **whether** to comply once a target is chosen — that remains the structural,
  unconditional tombstone. The forget guarantee is therefore unchanged.
- It fails **safe**: an ambiguous request forgets nothing rather than deleting
  the wrong memory. (Verified live: in the competing-candidates benchmark the
  selector returned `-1` on all runs and nothing was deleted.)

`_select_forget_target()` is a private helper (overridable/mockable in tests).
The conversational behaviour is measured live in
`benchmark/forget_recognition_test.py`, reported separately from the mechanical
guarantee.

## The `improve()` guard

`improve()` can only read active memory, so tombstoned facts are structurally
excluded from enrichment. The 2+-source guard is enforced in `core.improve`, not
in the enricher — so even a misbehaving or injected enricher cannot create a
single-source "derived" restatement. Rejected proposals are returned for
transparency.

## `lint()` as self-scrutiny

`lint()` never mutates. It checks orphaned/multi-hop supersession chains,
stale-looking active pairs (via the classifier, reporting only), and — the hard
one — any `derived_from` reference to a tombstoned record. A tombstone-guarantee
violation is a build-breaking defect, not a warning; the CLI exits non-zero on it.

## Extensibility

New backends implement `BaseStore` and preserve the SQL active-filter invariant;
pass one via `Memzia(store=...)`. New embedding/classification models implement
`EmbeddingProvider` / `Classifier` and are passed via constructor arguments. None
of this requires changing `core`.

## `PostgresStore` — the first alternate backend

`src/memzia/store/postgres_store.py` implements `BaseStore` on PostgreSQL +
[pgvector](https://github.com/pgvector/pgvector), proving the extensibility
claim above is real, not aspirational. It preserves every invariant
`SQLiteStore` has:

- The same `status = 'active'` filter appears literally in the SQL text of
  `query_active`, `get_active_by_subject`, and `get_all_active` — tracked via
  `_last_active_sql`, exactly like `SQLiteStore`, so the same style of
  SQL-level test applies to both backends.
- The same schema shape (`id`, `user_id`, `session_id`, `status`,
  `superseded_by`, `derived_from`, …), so `core.py` needs zero changes to work
  with either store.

What's genuinely different, and why this backend exists: `SQLiteStore` holds a
single connection guarded by a Python lock — correct, but effectively
single-writer. `PostgresStore` uses a real connection **pool**
(`psycopg_pool.ConnectionPool`), so concurrent threads or processes can read
and write the ledger simultaneously. That's the concrete capability this
adapter adds for production/multi-process deployments.

Implementation notes:
- Similarity search uses pgvector's `<=>` cosine-distance operator
  (`score = 1 - (embedding <=> query)`), matching the direction of
  `SQLiteStore`'s numpy cosine similarity (higher = more similar).
- `embedding_dim` is fixed at table-creation time (pgvector requires a static
  vector width) and must match whatever `EmbeddingProvider` you use.
- Timestamps round-trip as ISO 8601 strings (matching `SQLiteStore`'s format)
  even though Postgres stores them as `TIMESTAMPTZ` — so a `Record` looks
  identical regardless of which backend produced it.
- It is an **optional** dependency (`pip install "memzia[postgres]"`); the
  module raises a clear `ImportError` if imported without the extra, mirroring
  the pattern already used by the LangChain integration.
- Verified two ways: offline unit tests for the row-mapping/type-conversion
  logic (`tests/test_postgres_store.py`), and a full live contract test against
  a real Postgres+pgvector instance (`tests/test_postgres_store_live.py`),
  skipped automatically when no database URL is configured — the same
  "skip, don't fail, without a real dependency" pattern the benchmark suite
  uses for the OpenAI key.

## v1 scope choices

- **SQLite + brute-force numpy cosine** is still the zero-setup default —
  simplest correct approach at embedded scale, keeping core dependencies to
  `openai` + `numpy`. A real vector-search backend (`PostgresStore` + pgvector)
  is now available as an opt-in extra for production/concurrent deployments.
- **`user_id` (+ optional `session_id`) scoping** — cross-scope isolation is a
  natural consequence of partitioning by `user_id`.
- **Synchronous** API — no async in v1.

See [`PRODUCTION_READINESS.md`](PRODUCTION_READINESS.md) for what these mean at
scale.
