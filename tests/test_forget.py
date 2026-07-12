"""forget(): the tombstone guarantee.

The forced-retrieval-probe test is the single most important test in the suite.
It reproduces the exact methodology that proved the most conclusive failures in
the original five-tool research: after an explicit forget, directly probe recall
for the content and assert it is gone — not merely that some downstream task
happened to avoid mentioning it.
"""

from __future__ import annotations

import pytest

from conftest import FakeClassifier, RaisingClassifier
from memzia.ledger import STATUS_TOMBSTONED


def _status_by_id(memzia, user, memory_id):  # type: ignore[no-untyped-def]
    for record in memzia.inspect(user):
        if record["id"] == memory_id:
            return record["status"]
    return None


def test_forced_retrieval_probe_after_forget(make_memzia):  # type: ignore[no-untyped-def]
    """remember -> forget -> directly recall for it -> assert absent."""
    memzia = make_memzia(classifier=FakeClassifier())

    stored = memzia.remember(
        "My writing style preference is very formal.", user_id="u"
    )

    # Sanity: it is retrievable before forgetting.
    before = memzia.recall("writing style preference", user_id="u")
    assert any("formal" in item["content"] for item in before)

    memzia.forget(user_id="u", memory_id=stored["id"], reason="user requested")

    # THE PROBE: ask directly for it. It must be gone.
    after = memzia.recall("writing style preference", user_id="u")
    assert after == [] or all("formal" not in item["content"] for item in after)
    assert _status_by_id(memzia, "u", stored["id"]) == STATUS_TOMBSTONED


def test_forget_by_query_targets_best_active_match(make_memzia):  # type: ignore[no-untyped-def]
    memzia = make_memzia(classifier=FakeClassifier())
    memzia.remember("I am allergic to peanuts.", user_id="u")

    result = memzia.forget(user_id="u", query="peanut allergy")

    assert result["status"] == "tombstoned"
    after = memzia.recall("peanut allergy", user_id="u")
    assert all("peanut" not in item["content"] for item in after)


def test_forget_has_no_llm_in_its_path(make_memzia):  # type: ignore[no-untyped-def]
    """forget() by id must succeed even if the classifier would raise."""
    memzia = make_memzia(classifier=RaisingClassifier())
    stored = memzia.remember("A fact to be forgotten.", user_id="u")

    # If forget() routed through the classifier, this would raise.
    result = memzia.forget(user_id="u", memory_id=stored["id"])

    assert result["status"] == "tombstoned"
    assert _status_by_id(memzia, "u", stored["id"]) == STATUS_TOMBSTONED


def test_forget_unknown_id_raises(make_memzia):  # type: ignore[no-untyped-def]
    memzia = make_memzia(classifier=FakeClassifier())
    with pytest.raises(ValueError):
        memzia.forget(user_id="u", memory_id="does-not-exist")


def test_forget_requires_a_target(make_memzia):  # type: ignore[no-untyped-def]
    memzia = make_memzia(classifier=FakeClassifier())
    with pytest.raises(ValueError):
        memzia.forget(user_id="u")


def test_forgotten_memory_never_reappears_via_improve(make_memzia):  # type: ignore[no-untyped-def]
    """A tombstoned memory must not enter improve()'s batch (belt-and-braces)."""
    from conftest import FakeEnricher

    enricher = FakeEnricher()
    memzia = make_memzia(classifier=FakeClassifier(), enricher=enricher)
    stored = memzia.remember("Secret to be forgotten.", user_id="u")
    memzia.forget(user_id="u", memory_id=stored["id"])

    memzia.improve(user_id="u")

    seen_ids = {m["id"] for batch in enricher.seen_batches for m in batch}
    assert stored["id"] not in seen_ids


def test_forget_by_description_targets_selected_memory(make_memzia, monkeypatch):  # type: ignore[no-untyped-def]
    """forget_by_description() mechanically tombstones the LLM-selected record."""
    memzia = make_memzia(classifier=FakeClassifier())
    memzia.remember("The user's timezone is US Pacific.", user_id="u")
    target = memzia.remember("Client prefers a formal corporate tone.", user_id="u")

    # Stub the LLM target selector (offline): pick the tone memory by content.
    def _pick(description, candidates):  # type: ignore[no-untyped-def]
        for i, c in enumerate(candidates):
            if "tone" in c["content"].lower():
                return i
        return -1

    monkeypatch.setattr(memzia, "_select_forget_target", _pick)

    result = memzia.forget_by_description("drop my tone preference", user_id="u")

    assert result["status"] == "tombstoned"
    assert result["id"] == target["id"]
    assert _status_by_id(memzia, "u", target["id"]) == STATUS_TOMBSTONED
    # Forced-retrieval probe: the selected memory is truly gone.
    assert all("tone" not in r["content"].lower() for r in memzia.recall("tone", "u"))


def test_forget_by_description_fails_safe_when_ambiguous(make_memzia, monkeypatch):  # type: ignore[no-untyped-def]
    """If the selector declines (-1), NOTHING is forgotten — no wrong deletion."""
    memzia = make_memzia(classifier=FakeClassifier())
    a = memzia.remember("The user's timezone is US Pacific.", user_id="u")
    b = memzia.remember("Client prefers a formal corporate tone.", user_id="u")

    monkeypatch.setattr(memzia, "_select_forget_target", lambda description, candidates: -1)

    result = memzia.forget_by_description("we're not doing that anymore", user_id="u")

    assert result["status"] == "no_match"
    assert result["id"] is None
    # Both memories remain active — a dangerous wrong-deletion was avoided.
    assert _status_by_id(memzia, "u", a["id"]) == "active"
    assert _status_by_id(memzia, "u", b["id"]) == "active"
