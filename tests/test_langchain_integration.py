"""LangChain BaseMemory adapter round-trips through Memzia (offline)."""

from __future__ import annotations

import pytest

from conftest import FakeClassifier

pytest.importorskip("langchain_core")

from memzia.integrations.langchain_memory import MemziaMemory  # noqa: E402


def test_memory_variables_reports_key(make_memzia):  # type: ignore[no-untyped-def]
    memzia = make_memzia(classifier=FakeClassifier())
    memory = MemziaMemory(memzia=memzia, user_id="u", memory_key="history")
    assert memory.memory_variables == ["history"]


def test_save_context_then_load_roundtrips(make_memzia):  # type: ignore[no-untyped-def]
    memzia = make_memzia(classifier=FakeClassifier())
    memory = MemziaMemory(memzia=memzia, user_id="u", memory_key="history")

    memory.save_context({"input": "I work at Acme Corp."}, {"output": "noted"})
    loaded = memory.load_memory_variables({"input": "where do I work?"})

    assert "history" in loaded
    assert "Acme" in loaded["history"]


def test_update_supersedes_via_adapter(make_memzia):  # type: ignore[no-untyped-def]
    # Classifier says every new turn contradicts the prior one.
    memzia = make_memzia(classifier=FakeClassifier(rule=lambda n, e: "contradicts"))
    memory = MemziaMemory(memzia=memzia, user_id="u")

    memory.save_context({"input": "I use SSO to log in."}, {"output": "ok"})
    memory.save_context({"input": "I now use email and password."}, {"output": "ok"})

    loaded = memory.load_memory_variables({"input": "how do I log in?"})
    assert "SSO" not in loaded["history"]
    assert "email and password" in loaded["history"]


def test_clear_is_a_noop(make_memzia):  # type: ignore[no-untyped-def]
    memzia = make_memzia(classifier=FakeClassifier())
    memory = MemziaMemory(memzia=memzia, user_id="u")
    memory.save_context({"input": "A durable fact."}, {"output": "ok"})

    memory.clear()  # must not wipe the ledger

    loaded = memory.load_memory_variables({"input": "durable"})
    assert "durable fact" in loaded["history"].lower()
