# CLAUDE.md

Guidance for Claude Code (claude.ai/code) and other contributors working in this
repository.

## Project overview

Memzia is a self-contained, plug-and-play memory library for AI agents. It exists
to close one validated gap: hands-on testing of five funded memory platforms
(Zep, Mem0, Hindsight, Supermemory, Cognee) found that none could guarantee an
updated or forgotten fact actually stops influencing future output. Memzia's core
assumption is that **lifecycle correctness — not storage cleverness — is the
product.**

`pip install memzia`. One OpenAI key. No other vendor account required.

Orientation docs (read these before non-trivial changes):
- [`docs/PROJECT_REPORT.md`](docs/PROJECT_REPORT.md) — plain-language tour of every folder, file, and flow.
- [`docs/architecture.md`](docs/architecture.md) — design decisions and invariants.
- [`docs/api-reference.md`](docs/api-reference.md) — signatures for the engine, store, providers, CLI.
- [`docs/PRODUCTION_READINESS.md`](docs/PRODUCTION_READINESS.md) — honest scope/limits verdict.

## Repository layout

`src/` layout (`src/memzia/`, not a flat `memzia/memzia/`) — the modern
convention that stops tests importing an uninstalled copy. Standard OSS packaging
ships alongside: `.github/workflows/` (CI), `CONTRIBUTING.md`,
`CODE_OF_CONDUCT.md`, `SECURITY.md`, `CHANGELOG.md`, a `py.typed` marker (PEP
561), a `Makefile`, and `.pre-commit-config.yaml`. Treat this as part of the
correctness bar, not decoration.

## Architecture

### The four verbs (`src/memzia/core.py`)

| Verb | Guarantee |
|---|---|
| `remember()` | Classifies new content against existing active memories (`contradicts`/`updates`/`extends`/`unrelated`) before storing. Contradicting/updating candidates are marked `superseded` in the same call. The new active record is stored *before* superseding candidates, so a failure can never orphan a `superseded_by` pointer. |
| `recall()` | Queries `WHERE status='active'` at the SQL level, then filters again in Python. Superseded/tombstoned records must never appear. |
| `improve()` | Batch enrichment across active memories — merges redundant facts, derives higher-level patterns, bridges session memory to permanent. Never reads `tombstoned` records. **Guard:** a derived memory requires 2+ distinct active sources, enforced in `core` (not the enricher). |
| `forget()` | Direct, permanent status mutation to `tombstoned`. **No LLM in this path.** A structural guarantee, not a conversational one. |

### Diagnostic companion — `lint()` (`src/memzia/lint.py`)

Read-only, never mutates. Reports orphaned/multi-hop `superseded_by` chains,
stale-looking active pairs (via the classifier, reporting only), and — the hard
one — any `derived_from` reference to a `tombstoned` record. A tombstone-guarantee
violation is a build-breaking defect; the CLI exits non-zero on it.

### Storage — `src/memzia/store/`

- `base.py` — `BaseStore` abstract interface; all future backends implement it.
- `sqlite_store.py` — SQLite ledger + brute-force numpy cosine similarity (no
  heavyweight vector DB in v1).

**Critical invariant:** every query method that returns memory to a caller
includes `status = 'active'` in its SQL `WHERE` clause. The store has no
Python-side status filter — the redundant Python guard lives in `core.recall()`.
Do not weaken either layer, and preserve the SQL clause in any new query method.

### Injectable LLM concerns

`embeddings.py` (embed), `classify.py` (relationship), and `enrich.py`
(`improve()`'s batch pass) are each an abstract interface with a lazily-constructed
OpenAI default. This is what lets the unit suite run fully offline and lets
backends/models be swapped without touching `core`.

### Ledger schema

```
memories: id, user_id, session_id, content, embedding, subject_tag,
          status ('active'|'superseded'|'tombstoned'),
          superseded_by, superseded_at, tombstoned_at, tombstone_reason,
          derived_from (JSON list, set by improve()), created_at
```

### CLI — `src/memzia/cli.py`

`memzia remember / recall / improve / forget / lint / inspect` (stdlib argparse).
`inspect` is a required observability surface showing every record's true state.
`inspect` and structural `lint` work with no API key.

### LangChain integration — `src/memzia/integrations/langchain_memory.py`

Optional extra; core install must not require `langchain`. Targets
`langchain_core.memory.BaseMemory` (LangChain 0.3.x).

## Benchmark suite — `benchmark/`

Replays the four research scenarios (Personal Work Brain; Client Relationship
update + scope; Team Handoff direction change + scope; Delete/Forget with a forced
retrieval probe) against a live Memzia. `python benchmark/run_benchmark.py`
(requires `OPENAI_API_KEY`). **This is the only part of the project that touches a
real LLM.** Results land in `benchmark/results/` (gitignored).

## Testing

`pytest tests/` — must pass with **no API key present**. `tests/conftest.py`
injects deterministic fakes and an autouse fixture that makes constructing a real
OpenAI client raise, so the suite provably cannot hit the network. The three
load-bearing tests: `test_forget.py` (forced-retrieval probe), `test_recall.py`
(fails if the SQL `status='active'` clause is removed), `test_lint.py` (orphan +
tombstone-violation detection). Never weaken these to make them pass.

## Environment

Dependencies (package + dev tools) install inside `.venv`, never globally.
`.env`: `OPENAI_API_KEY=...` (see `.env.example`). Never commit `.env`, `*.db`, or
anything resembling a key — `.gitignore` excludes them.

## Running things

```bash
python -m venv .venv && .venv\Scripts\activate     # (source .venv/bin/activate on macOS/Linux)
pip install -e ".[dev,langchain]"
pytest tests/                 # no API key needed
ruff check . && mypy src/memzia
python benchmark/run_benchmark.py   # the one command that touches a real LLM
memzia inspect --user <id>
memzia lint --user <id>
```
