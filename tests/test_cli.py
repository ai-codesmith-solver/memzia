"""CLI argument handling — in particular, --db works before AND after the subcommand."""

from __future__ import annotations

import uuid

from conftest import FakeEmbedder
from memzia import cli
from memzia.store.sqlite_store import SQLiteStore


def _seed(db_path: str, user: str, content: str) -> None:
    store = SQLiteStore(db_path)
    store.add(
        {
            "id": uuid.uuid4().hex,
            "user_id": user,
            "session_id": None,
            "content": content,
            "embedding": FakeEmbedder().embed(content),
            "subject_tag": None,
            "status": "active",
            "superseded_by": None,
            "superseded_at": None,
            "tombstoned_at": None,
            "tombstone_reason": None,
            "derived_from": None,
            "created_at": "2026-01-01T00:00:00+00:00",
        }
    )
    store.close()


def test_db_flag_before_subcommand():  # type: ignore[no-untyped-def]
    args = cli.build_parser().parse_args(["--db", "before.db", "inspect", "--user", "u"])
    assert args.db == "before.db"


def test_db_flag_after_subcommand():  # type: ignore[no-untyped-def]
    args = cli.build_parser().parse_args(["inspect", "--user", "u", "--db", "after.db"])
    assert args.db == "after.db"


def test_db_flag_defaults_when_absent():  # type: ignore[no-untyped-def]
    args = cli.build_parser().parse_args(["inspect", "--user", "u"])
    assert args.db == "./memzia.db"


def test_inspect_reads_correct_db_in_either_position(tmp_path, capsys):  # type: ignore[no-untyped-def]
    db = str(tmp_path / "cli.db")
    _seed(db, "u", "hello from the cli test")

    assert cli.main(["--db", db, "inspect", "--user", "u"]) == 0
    assert "hello from the cli test" in capsys.readouterr().out

    assert cli.main(["inspect", "--user", "u", "--db", db]) == 0
    assert "hello from the cli test" in capsys.readouterr().out
