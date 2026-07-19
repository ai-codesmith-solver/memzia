# Memzia — Complete Project Report

> This is the "understand everything" document. It explains **what Memzia is, why
> it exists, every folder and file, how each piece works, and how the whole thing
> flows together** — in plain language, assuming no prior look at the code. Read
> this top to bottom and you will have a full mental model of the project.

---

## 1. What Memzia is (in one minute)

Memzia is a **memory library for AI agents**. You give it facts about a user
("I prefer formal emails", "my client moved off SSO"), and later ask it what it
knows. It returns the facts that are *currently true* — and nothing that has been
corrected or deleted.

That last part is the entire reason Memzia exists.

Most "AI memory" tools are really just **storage + search**: they save text and
find similar text later. What they don't do reliably is manage the *lifecycle* of
a fact — what happens when a fact changes, or when the user says "forget that."
Testing of five funded platforms (Zep, Mem0, Hindsight, Supermemory, Cognee)
found that **all of them could still surface a corrected or forgotten fact after
being told it was outdated.** That's the gap Memzia closes.

Memzia's promise:

- **Update a fact** → the old version is no longer retrievable.
- **Forget a fact** → it is permanently gone, guaranteed by structure, not by
  asking an LLM nicely.

---

## 2. The one big idea: the ledger

Everything in Memzia rests on a single concept — the **ledger**. Think of it as a
table where every memory is one row, and each row has a **status**:

| Status | Meaning | Retrievable? |
|---|---|---|
| `active` | The current, true version of a fact | ✅ Yes |
| `superseded` | An old version that a newer fact replaced | ❌ No |
| `tombstoned` | Explicitly forgotten | ❌ No, ever |

A memory moves through these states and **never moves back**:

```
                 remember() sees a contradiction / update
   active  ─────────────────────────────────────────────►  superseded
      │
      │  forget()
      ▼
  tombstoned   (permanent)
```

The **golden rule**: any query that returns memory to a caller only ever selects
rows where `status = 'active'`. Corrected and forgotten facts are filtered out at
the database level. This single rule is what the five competitor tools failed to
enforce, and it is enforced in Memzia in two independent places (belt and braces).

---

## 3. Repository tour — every folder, plain language

```
memzia/
├── src/memzia/            ← the library itself
│   ├── __init__.py        Public exports (the Memzia class + extension points)
│   ├── core.py            The engine: remember / recall / improve / forget / compose / lint
│   ├── ledger.py          The status vocabulary and transition rules (no dependencies)
│   ├── classify.py        The LLM call that labels a new fact vs an old one
│   ├── embeddings.py      Turns text into vectors (pluggable; OpenAI by default)
│   ├── enrich.py          The LLM call improve() uses to propose merges/derived facts
│   ├── compose.py         Optional: writes a recency-aware answer from recalled memory
│   ├── lint.py            Read-only self-audit of the ledger's health
│   ├── cli.py             The `memzia` command-line tool
│   ├── py.typed           A marker saying "this package ships type hints"
│   ├── store/
│   │   ├── base.py        BaseStore: the abstract storage contract every backend obeys
│   │   └── sqlite_store.py The v1 backend: SQLite + brute-force vector search
│   └── integrations/
│       └── langchain_memory.py  A LangChain-compatible memory adapter
├── tests/                 The offline, mocked unit suite (no API key needed)
├── benchmark/             The one place that hits a real LLM — proves it works for real
├── examples/              Runnable usage examples
├── docs/                  This report + architecture + API reference + images
├── .github/workflows/     CI: run tests (no key), run lint, publish on tag
└── (packaging)            pyproject.toml, Makefile, pre-commit, community health files
```

The `src/` layout (rather than a flat `memzia/`) is the modern Python standard —
it prevents tests from accidentally importing an uninstalled copy of the package.

---

## 4. The data model, explained

Every memory is one row in the SQLite table `memories`:

| Column | What it holds |
|---|---|
| `id` | A unique id (UUID) |
| `user_id` | Whose memory this is — the primary scoping key |
| `session_id` | Optional finer scope (e.g. one conversation); `NULL` = permanent |
| `content` | The actual fact, as text |
| `embedding` | The fact as a vector (for similarity search), stored as bytes |
| `subject_tag` | Optional coarse grouping (unused in v1 — see §7) |
| `status` | `active` / `superseded` / `tombstoned` |
| `superseded_by` | If superseded, the id of the newer fact that replaced it |
| `superseded_at` | When it was superseded |
| `tombstoned_at` | When it was forgotten |
| `tombstone_reason` | Why it was forgotten (e.g. "user requested") |
| `derived_from` | If created by `improve()`, the source fact ids it was built from |
| `created_at` | When it was first stored |

Nothing is ever deleted from this table. "Forgetting" is a status change, not a
row deletion — which is what makes the ledger auditable (`inspect` and `lint` can
still see the whole history).

---

## 5. How each verb works, step by step

### `remember(content, user_id, session_id=None)`

1. Turn `content` into a vector (embedding).
2. Find the most similar **active** memories for this user (the "candidates").
3. Store the new fact as `active` immediately (so a crash can't leave a dangling
   pointer).
4. Ask the classifier, one candidate at a time: is the new fact `contradicts`,
   `updates`, `extends`, or `unrelated` to this old one?
5. For any `contradicts`/`updates` result → mark that old memory `superseded`,
   pointing `superseded_by` at the new fact.
6. Return a summary: the new id, which memories it superseded, and the
   relationship label (for observability).

**Why store-then-supersede, not the reverse?** If we marked the old one
superseded first and then failed to store the new one, the old fact would point
at a memory that doesn't exist — a corrupt ledger. Storing first avoids that.

### `recall(query, user_id, top_k=5)`

1. Turn `query` into a vector.
2. Ask the store for the top-k **active** memories by similarity. The store's SQL
   literally says `WHERE status = 'active'`.
3. Filter **again** in Python, keeping only `active` rows, before returning.
4. Return a list of `{id, content, created_at, score}`.

Two filters, on purpose. The SQL filter is the real guarantee; the Python filter
is a redundant safety net. A superseded or tombstoned fact cannot get through
either.

### `improve(user_id, session_id=None)`

1. Gather this user's **active** memories (tombstoned ones are impossible to
   include — the query only returns active rows).
2. Send them to the enricher, which proposes **merges** (two redundant facts into
   one) and **derived** facts (a higher-level pattern across several facts).
3. **The guard:** accept a proposal only if it genuinely synthesises **2 or more**
   real source memories. A "derived" fact built from just one memory is rejected
   and reported. This stops the ledger filling with vague, generic restatements —
   the exact weakness seen in some competitors.
4. For accepted proposals: store the new derived fact (recording its
   `derived_from` sources) and mark the source facts `superseded`.
5. If a `session_id` was given, **bridge** that session's active memories into
   permanent scope (`session_id = NULL`).
6. Return what was merged, derived, bridged, and what the guard rejected.

### `forget(user_id, memory_id=None, query=None, reason=...)`

1. Find the target — either by exact `memory_id`, or by finding the best-matching
   active memory for a `query`.
2. Flip its status to `tombstoned`, recording the time and reason.
3. Done. **There is no LLM anywhere in this path.** Nothing can "decide" not to
   comply. (Embedding a query to find the target is not a decision — the tombstone
   is unconditional once the target is found.)

**Conversational forget — `forget_by_description()`.** `forget()` above is the
mechanical primitive. For natural requests like "we're not doing that anymore,
forget it," there's a separate helper: it recalls the active candidates, asks the
LLM which record the user means, then calls the mechanical `forget(memory_id=…)`.
The LLM only chooses *which* memory — it never decides *whether* to comply, so the
guarantee is unchanged — and it **fails safe**: if the request is ambiguous, it
forgets nothing rather than deleting the wrong memory. This split (LLM picks the
target; structure does the deleting) is verified live in
`benchmark/forget_recognition_test.py`, reported separately from the mechanical
guarantee.

### `compose(query, user_id, recalled=None)` (optional helper)

Recalls active memory (if not supplied), then asks an LLM to write an answer,
with an explicit instruction: *prefer recent info, and do not try to reconstruct
anything not present — superseded/forgotten memory has already been removed.*
This stops a model from "helpfully" re-inventing the very facts the ledger
excluded.

### `lint(user_id)` (read-only diagnostic)

Audits the ledger and reports three things, mutating nothing:

1. **Orphaned chains** — a superseded record whose `superseded_by` is missing,
   points nowhere, or points to *another* superseded record (a multi-hop chain
   that should have collapsed to the current active tip).
2. **Stale-looking active pairs** — two active facts that look like one should
   have superseded the other but didn't (needs a classifier; reporting only).
3. **Tombstone-guarantee violations** — any derived fact that references a
   *tombstoned* source. This is a hard failure: it would mean a forgotten fact
   leaked back in through `improve()`. The CLI exits non-zero if this is found.

`lint` is Memzia checking itself for the same class of bug it found in others.

---

## 6. The critical invariant (and why two layers)

> Every store method that returns memory to a caller puts `status = 'active'` in
> the SQL query itself.

In `sqlite_store.py`, the methods `query_active`, `get_active_by_subject`, and
`get_all_active` all carry this clause. Crucially, the store has **no** Python-side
status filter — so the test in `tests/test_recall.py` calls the store directly and
would fail immediately if the SQL clause were ever removed. The *second*,
redundant Python filter lives one level up, in `core.recall()`. Two independent
layers, tested independently.

---

## 7. Why the LLM parts are "injectable" (and how tests stay free)

Three things talk to OpenAI: embeddings (`embeddings.py`), classification
(`classify.py`), and enrichment (`enrich.py`). Each is defined as an **abstract
interface** with a default OpenAI implementation whose network client is built
**lazily** (only on first real use).

This design does two jobs:

- **Testing:** the unit suite injects deterministic fake providers, so tests run
  offline, free, and identically every time. A safety fixture even replaces the
  real OpenAI client with one that *raises* if constructed — so if any code ever
  tried to reach the network during a test, the test fails loudly.
- **Extensibility:** you can swap in a different embedding model or classifier
  without touching the engine.

(The `subject_tag` column exists for future coarse grouping but is intentionally
left `None` in v1: candidate selection uses the embedding neighbourhood over *all*
active memories, because a wrong subject tag could hide a contradiction and let a
stale fact survive — the precise failure Memzia exists to prevent.)

---

## 8. Storage internals

`SQLiteStore` keeps facts in SQLite and does vector search the simplest correct
way for v1: it loads the (already active-filtered) candidate rows, computes cosine
similarity in numpy, and ranks them. No heavyweight vector database is required.
This is fast enough at the local/embedded scale v1 targets, and it keeps the
dependency list to just `openai` and `numpy`.

The `BaseStore` abstract class in `store/base.py` is the contract. Swapping to
a different backend means writing a new `BaseStore` — the engine doesn't
change. `PostgresStore` (§17 below) proves this is real, not aspirational.
That's how v1 stays simple without painting itself into a corner.

---

## 9. The CLI

`cli.py` exposes `memzia remember / recall / improve / forget / inspect / lint`
using only the standard-library `argparse` (no extra dependency).

- `inspect` and structural `lint` work **without** an API key (they only read the
  ledger).
- `remember / recall / improve / forget` need `OPENAI_API_KEY` and say so clearly
  if it's missing.
- `lint` exits non-zero **only** on a tombstone-guarantee violation (a hard
  correctness failure); orphans and stale pairs are surfaced as warnings.

`inspect` is the required observability surface: it prints every record with its
true status, what superseded it, and any tombstone reason.

---

## 10. The LangChain adapter

`integrations/langchain_memory.py` wraps a `Memzia` instance in LangChain's
`BaseMemory` interface. On each turn it stores the human input via `remember()`
(so corrections supersede), and injects prior context via `recall()` (active
memory only — a forgotten fact is never re-injected into the prompt). `clear()`
is intentionally a no-op: Memzia never bulk-wipes a user's memory; forgetting is
always an explicit, audited per-fact `forget()`. LangChain is an **optional**
dependency (`pip install "memzia[langchain]"`); core install never requires it.

---

## 11. The benchmark — what each scenario proves

`benchmark/run_benchmark.py` replays the four research scenarios against a live
Memzia (real OpenAI calls) and writes an inspectable result file:

1. **Personal Work Brain** — a style preference is captured and doesn't bleed a
   casual internal tone into a formal external email (capture + boundary).
2. **Client Relationship** — an SSO fact is corrected to email/password; the old
   fact is superseded and a login probe returns only the new one. A second
   client's memory stays isolated (update + scope).
3. **Team Handoff** — a project's direction changes; the original is superseded
   and only the pivot is active. An unrelated project stays isolated.
4. **Delete / Forget** — the decisive one. After `forget()`, both a **forced
   retrieval probe** and a natural task confirm the preference is gone.

Scenarios 2 and 3 verify supersession by **record identity** (the old id is in the
new fact's `superseded` list and absent from recall) rather than fragile text
matching — because the *update* fact naturally mentions the old thing to say it's
gone.

---

## 12. Testing philosophy

- `tests/` must pass **with no API key**. That's the proof the LLM parts are truly
  mocked, not just claimed to be.
- The three load-bearing tests: the forced-retrieval-probe test in
  `test_forget.py`, the SQL-level test in `test_recall.py`, and the
  tombstone-violation test in `test_lint.py`.
- Anything that needs a real LLM to be meaningful lives in `benchmark/`, never in
  `tests/`.

---

## 13. How you (a developer) use it

```python
from memzia import Memzia
m = Memzia(llm_api_key="sk-...", db_path="./my_agent.db")

m.remember("The customer's plan is Pro tier.", user_id="cust_42")
m.remember("Customer upgraded to Enterprise tier.", user_id="cust_42")  # supersedes Pro
m.recall("what plan is the customer on?", user_id="cust_42")            # -> Enterprise only
m.forget(user_id="cust_42", query="customer plan tier")                 # gone
```

Scoping is by `user_id` (and optional `session_id`). Different clients/projects =
different `user_id` values, which gives you scope isolation for free: one scope's
recall never sees another's memory.

---

## 14. End-to-end flow, as a story

> A support agent stores "ACME logs in via SSO." Weeks later, ACME migrates, and
> the agent stores "ACME moved off SSO; now email/password." Memzia embeds the new
> fact, finds the old SSO fact as a similar active memory, asks the classifier —
> which says *contradicts* — and marks the SSO fact `superseded`, pointing it at
> the new one. Next time anyone asks "how does ACME log in?", `recall()` runs
> `WHERE status='active'`, so the SSO fact simply isn't in the candidate set. If
> the agent later runs `forget()` on the login fact entirely, it's tombstoned and
> gone from every future answer. `inspect` still shows the whole history for
> audit; `lint` confirms no forgotten fact ever leaked back in.

---

## 15. Extending Memzia

Implement a new `BaseStore` that honours the same `status = 'active'` invariant
in its queries, and pass it via `Memzia(store=YourStore(...))`. Nothing else
changes. Swap the embedding model or classifier the same way via the
`embedder` / `classifier` constructor arguments. `PostgresStore` (next section)
is a real, shipped example of exactly this — not a hypothetical.

---

## 16. `PostgresStore` — the first real `BaseStore` adapter

`src/memzia/store/postgres_store.py` (optional: `pip install "memzia[postgres]"`)
implements the same contract as `SQLiteStore` on PostgreSQL + pgvector. The one
concrete capability it adds: a real connection **pool**
(`psycopg_pool.ConnectionPool`) instead of a single lock-guarded connection, so
concurrent threads/processes can read and write the ledger at once — the thing
`SQLiteStore`'s single-writer model can't offer.

```python
from memzia import Memzia
from memzia.store.postgres_store import PostgresStore

store = PostgresStore("postgresql://user:pass@host/dbname?sslmode=require")
memzia = Memzia(llm_api_key="sk-...", store=store)
```

It creates its own schema (and the `vector` extension, if it has permission)
automatically. The CLI works with it directly too —
`memzia --db "postgresql://..." inspect --user <id>` — `--db` detects the
scheme and routes to `PostgresStore` transparently.

What's actually verified in `tests/test_postgres_store_live.py` (live against a
real database, not mocked): the storage contract (same coverage as
`SQLiteStore`'s tests), the **full `Memzia` engine** on top of it
(remember/recall/forget/`forget_by_description`/`improve`/`lint` — not just the
store's isolated methods), a **genuine concurrency test** (20 threads writing
through the same pool at once, all persisted correctly — the actual capability
this backend exists to add), and a **failure-path test** confirming a
dimension mismatch fails loudly via a real Postgres error rather than silently
corrupting data.

Full design rationale is in
**[`docs/architecture.md`](architecture.md#postgresstore--the-first-alternate-backend)**.
Note this solves *concurrency*, not *O(n) search scaling* — it still does an
exact nearest-neighbor scan, same as `SQLiteStore`; see
`docs/PRODUCTION_READINESS.md` for what's still open there (including one
honest gap: CI doesn't run this live suite today, since no database secret is
configured there).

---

## 17. Limitations & production considerations

v1 is an embedded, single-node library by default. It is deliberately simple:
SQLite as the default store (Postgres now available as an opt-in extra),
brute-force vector search, synchronous OpenAI calls, `user_id`-based scoping. For
what those choices mean if you want to run Memzia at enterprise scale, and an
honest readiness verdict, see **[`docs/PRODUCTION_READINESS.md`](PRODUCTION_READINESS.md)**.
