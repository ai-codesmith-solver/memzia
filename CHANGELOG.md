# Changelog

All notable changes to this project are documented here. The format is based on
[Keep a Changelog](https://keepachangelog.com/en/1.0.0/), and this project
adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- `Memzia.forget_by_description()` — conversational, LLM-assisted forget that
  recalls active candidates, has the LLM identify *which* record is meant, then
  calls the mechanical `forget(memory_id=…)`. The LLM never decides whether to
  comply (the guarantee is unchanged); it only picks the target, and fails safe
  by forgetting nothing when the request is ambiguous.
- `benchmark/forget_recognition_test.py` — a live, LLM-in-the-loop benchmark for
  natural-language forget recognition (recognise the request + target the right
  memory + no false-positive deletes), reported separately from the mechanical
  forget guarantee.

## [0.1.3] - 2026-07-13

### Fixed

- Removed an internal project codename from `benchmark/scenarios.py` (used as a
  `user_id` and in remembered content in Scenario 3); replaced with generic
  identifiers. Test semantics are unchanged. This also required a one-time
  history rewrite (see repository notes) since the codename had been present
  since the initial commit.

## [0.1.2] - 2026-07-12

### Fixed

- README images (logo and architecture diagram) now use absolute
  `raw.githubusercontent.com` URLs so they render on PyPI. Relative paths only
  work on GitHub and showed as broken icons on the PyPI project page.

## [0.1.1] - 2026-07-12

### Fixed

- Corrected a stale test-count badge in the README (it was reporting an outdated
  number from before later test additions; the suite now has 45 tests).

## [0.1.0] - 2026-07-11

Initial release.

### Added

- The four-verb memory engine: `remember()`, `recall()`, `improve()`,
  `forget()`, plus the optional recency-aware `compose()` helper.
- Lifecycle correctness guarantees:
  - `remember()` classifies each new fact against active memories and supersedes
    what it contradicts/updates, in the same call.
  - `recall()` excludes superseded/tombstoned memory at the SQL level and again
    in Python.
  - `forget()` is a direct, permanent tombstone — no LLM in the path.
  - `improve()` only ever reads active memory and requires 2+ source memories to
    create a derived one (guard against generic/noisy storage).
- `lint()` read-only diagnostic: orphaned supersession chains, missed stale
  active pairs, and tombstone-guarantee violations.
- `SQLiteStore` behind a `BaseStore` interface, with brute-force numpy vector
  search (no heavyweight vector DB dependency in v1).
- CLI: `memzia remember/recall/improve/forget/lint/inspect`.
- LangChain `BaseMemory` adapter (`memzia[langchain]` extra).
- Reproducible benchmark suite covering the four research scenarios, including
  forced retrieval probes for the update and forget cases.

[Unreleased]: https://github.com/ai-codesmith-solver/memzia/compare/v0.1.3...HEAD
[0.1.3]: https://github.com/ai-codesmith-solver/memzia/compare/v0.1.2...v0.1.3
[0.1.2]: https://github.com/ai-codesmith-solver/memzia/compare/v0.1.1...v0.1.2
[0.1.1]: https://github.com/ai-codesmith-solver/memzia/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/ai-codesmith-solver/memzia/releases/tag/v0.1.0
