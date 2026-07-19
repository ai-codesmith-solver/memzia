"""Command-line interface: ``memzia remember/recall/improve/forget/lint/inspect``.

Uses only the standard-library ``argparse`` — no CLI dependency is added.

Key handling:
* ``inspect`` and structural ``lint`` work with NO API key present (they only
  read the ledger; ``lint``'s stale-pair check is simply skipped without a key).
* ``remember/recall/improve/forget`` require ``OPENAI_API_KEY`` (embedding and/or
  classification) and fail with a clear message if it is missing.

Backend selection: ``--db`` accepts either a SQLite file path (default) or a
Postgres connection string (``postgres://...`` / ``postgresql://...``), in
which case every command transparently uses ``PostgresStore`` instead —
requires ``pip install "memzia[postgres]"``.

Exit codes:
* ``lint`` exits non-zero ONLY when a tombstone-guarantee violation is found
  (a hard correctness failure). Orphans and stale pairs are surfaced as warnings
  but do not fail the command.
"""

from __future__ import annotations

import argparse
import os
import sys
from typing import Optional

from .classify import OpenAIClassifier
from .core import Memzia
from .lint import lint_ledger
from .store.base import BaseStore
from .store.sqlite_store import SQLiteStore

_DEFAULT_DB = "./memzia.db"
_POSTGRES_SCHEMES = ("postgres://", "postgresql://")


def _short(value: Optional[str], length: int = 8) -> str:
    if not value:
        return "-"
    return value[:length]


def _is_postgres_dsn(db: str) -> bool:
    return db.startswith(_POSTGRES_SCHEMES)


def _build_store(db: str) -> BaseStore:
    """Resolve ``--db`` to the right backend: a Postgres DSN or a SQLite path."""
    if _is_postgres_dsn(db):
        from .store.postgres_store import PostgresStore

        return PostgresStore(db)
    return SQLiteStore(db)


def _require_key() -> str:
    key = os.environ.get("OPENAI_API_KEY")
    if not key:
        print(
            "error: OPENAI_API_KEY is not set. This command needs it for "
            "embedding/classification. Set it and retry.",
            file=sys.stderr,
        )
        raise SystemExit(2)
    return key


def _build_memzia(db_path: str) -> Memzia:
    key = _require_key()
    return Memzia(llm_api_key=key, store=_build_store(db_path))


def _cmd_remember(args: argparse.Namespace) -> int:
    memzia = _build_memzia(args.db)
    result = memzia.remember(args.content, user_id=args.user, session_id=args.session)
    print(f"stored {_short(result['id'])} (relationship: {result['relationship']})")
    if result["superseded"]:
        print(f"  superseded: {', '.join(_short(s) for s in result['superseded'])}")
    return 0


def _cmd_recall(args: argparse.Namespace) -> int:
    memzia = _build_memzia(args.db)
    results = memzia.recall(args.query, user_id=args.user, top_k=args.top_k)
    if not results:
        print("(no active memories matched)")
        return 0
    for item in results:
        score = item.get("score")
        score_str = f"{score:.3f}" if score is not None else "n/a"
        print(f"[{score_str}] {_short(item['id'])}  {item['content']}")
    return 0


def _cmd_improve(args: argparse.Namespace) -> int:
    memzia = _build_memzia(args.db)
    result = memzia.improve(user_id=args.user, session_id=args.session)
    print(f"input active memories: {result['input_count']}")
    print(f"merged: {len(result['merged'])}  derived: {len(result['derived'])}")
    print(f"bridged (session->permanent): {len(result['bridged'])}")
    if result["rejected"]:
        print(f"rejected by guard rule: {len(result['rejected'])}")
        for r in result["rejected"]:
            print(f"  - {r['reason']}: {r['content'][:60]}")
    return 0


def _cmd_forget(args: argparse.Namespace) -> int:
    memzia = _build_memzia(args.db)
    try:
        result = memzia.forget(
            user_id=args.user,
            memory_id=args.id,
            query=args.query,
            reason=args.reason,
        )
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"tombstoned {_short(result['id'])} (reason: {result['reason']})")
    return 0


def _cmd_inspect(args: argparse.Namespace) -> int:
    store = _build_store(args.db)
    records = store.list_all(args.user)
    if not records:
        print(f"(no memories for user {args.user!r})")
        return 0
    header = f"{'ID':<10}{'STATUS':<12}{'SUPERSEDED_BY':<15}{'CREATED':<36}CONTENT"
    print(header)
    print("-" * len(header))
    for r in records:
        content = r["content"]
        if len(content) > 50:
            content = content[:47] + "..."
        line = (
            f"{_short(r['id']):<10}"
            f"{r['status']:<12}"
            f"{_short(r['superseded_by']):<15}"
            f"{(r['created_at'] or '-'):<36}"
            f"{content}"
        )
        print(line)
        if r["status"] == "tombstoned" and r["tombstone_reason"]:
            print(f"          reason: {r['tombstone_reason']}")
        if r["derived_from"]:
            print(
                "          derived_from: "
                + ", ".join(_short(s) for s in r["derived_from"])
            )
    return 0


def _cmd_lint(args: argparse.Namespace) -> int:
    store = _build_store(args.db)
    key = os.environ.get("OPENAI_API_KEY")
    classifier = OpenAIClassifier(api_key=key) if key else None
    result = lint_ledger(store, args.user, classifier=classifier)

    print(f"lint report for user {args.user!r}:")
    print(f"  orphans: {len(result['orphans'])}")
    for o in result["orphans"]:
        print(f"    - {_short(o['id'])}: {o['reason']}")
    print(f"  stale active pairs: {len(result['stale_pairs_found'])}")
    for p in result["stale_pairs_found"]:
        print(
            f"    - {_short(p['a_id'])} vs {_short(p['b_id'])} "
            f"({p['relationship']})"
        )
    print(f"  tombstone-guarantee violations: {len(result['tombstone_violations'])}")
    for v in result["tombstone_violations"]:
        print(f"    - {_short(v['id'])} -> {_short(v['derived_from_id'])}: {v['reason']}")
    for note in result["notes"]:
        print(f"  note: {note}")

    if result["tombstone_violations"]:
        print(
            "FAIL: tombstone-guarantee violation(s) found — this is a hard "
            "correctness failure.",
            file=sys.stderr,
        )
        return 1
    if result["orphans"] or result["stale_pairs_found"]:
        print("warning: soft findings above are worth reviewing (non-fatal).")
    else:
        print("clean.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="memzia", description="Memzia memory CLI.")
    parser.add_argument(
        "--db",
        default=_DEFAULT_DB,
        help=(
            f"SQLite file path (default: {_DEFAULT_DB}), or a Postgres DSN "
            "(postgres://... / postgresql://...) to use PostgresStore instead"
        ),
    )

    # --db is accepted BEFORE the subcommand (above) and AFTER it (via this parent
    # parser on every subcommand). SUPPRESS is deliberate: when --db is absent
    # after the subcommand it leaves the value already parsed before it, instead
    # of clobbering it back to the default.
    db_parent = argparse.ArgumentParser(add_help=False)
    db_parent.add_argument("--db", default=argparse.SUPPRESS, help=argparse.SUPPRESS)

    sub = parser.add_subparsers(dest="command", required=True)

    p_remember = sub.add_parser("remember", parents=[db_parent], help="store a new memory")
    p_remember.add_argument("content")
    p_remember.add_argument("--user", required=True)
    p_remember.add_argument("--session", default=None)
    p_remember.set_defaults(func=_cmd_remember)

    p_recall = sub.add_parser("recall", parents=[db_parent], help="retrieve active memories")
    p_recall.add_argument("query")
    p_recall.add_argument("--user", required=True)
    p_recall.add_argument("--top-k", type=int, default=5)
    p_recall.set_defaults(func=_cmd_recall)

    p_improve = sub.add_parser("improve", parents=[db_parent], help="batch-enrich memories")
    p_improve.add_argument("--user", required=True)
    p_improve.add_argument("--session", default=None)
    p_improve.set_defaults(func=_cmd_improve)

    p_forget = sub.add_parser("forget", parents=[db_parent], help="tombstone a memory")
    p_forget.add_argument("--user", required=True)
    group = p_forget.add_mutually_exclusive_group(required=True)
    group.add_argument("--id", default=None, help="exact memory id to forget")
    group.add_argument("--query", default=None, help="description of memory to forget")
    p_forget.add_argument("--reason", default="user requested")
    p_forget.set_defaults(func=_cmd_forget)

    p_lint = sub.add_parser("lint", parents=[db_parent], help="read-only ledger health-check")
    p_lint.add_argument("--user", required=True)
    p_lint.set_defaults(func=_cmd_lint)

    p_inspect = sub.add_parser("inspect", parents=[db_parent], help="list every record for a user")
    p_inspect.add_argument("--user", required=True)
    p_inspect.set_defaults(func=_cmd_inspect)

    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
