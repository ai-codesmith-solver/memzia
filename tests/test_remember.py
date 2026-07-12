"""remember(): contradicting facts supersede; extending/unrelated do not."""

from __future__ import annotations

from conftest import FakeClassifier
from memzia.ledger import STATUS_ACTIVE, STATUS_SUPERSEDED


def _status_by_id(memzia, user, memory_id):  # type: ignore[no-untyped-def]
    for record in memzia.inspect(user):
        if record["id"] == memory_id:
            return record["status"]
    return None


def test_contradicting_fact_supersedes_the_old_one(make_memzia):  # type: ignore[no-untyped-def]
    # The classifier says the second fact contradicts the first.
    classifier = FakeClassifier(rule=lambda new, existing: "contradicts")
    memzia = make_memzia(classifier=classifier)

    first = memzia.remember("I prefer a formal tone.", user_id="u")
    second = memzia.remember("I prefer a casual tone.", user_id="u")

    assert second["superseded"] == [first["id"]]
    assert second["relationship"] == "contradicts"
    assert _status_by_id(memzia, "u", first["id"]) == STATUS_SUPERSEDED
    assert _status_by_id(memzia, "u", second["id"]) == STATUS_ACTIVE


def test_updating_fact_supersedes_the_old_one(make_memzia):  # type: ignore[no-untyped-def]
    classifier = FakeClassifier(rule=lambda new, existing: "updates")
    memzia = make_memzia(classifier=classifier)

    first = memzia.remember("Client uses SSO login.", user_id="u")
    second = memzia.remember("Client now uses email/password login.", user_id="u")

    assert second["superseded"] == [first["id"]]
    assert _status_by_id(memzia, "u", first["id"]) == STATUS_SUPERSEDED


def test_extending_fact_does_not_supersede(make_memzia):  # type: ignore[no-untyped-def]
    classifier = FakeClassifier(rule=lambda new, existing: "extends")
    memzia = make_memzia(classifier=classifier)

    first = memzia.remember("I live in Berlin.", user_id="u")
    second = memzia.remember("My postal code is 10115.", user_id="u")

    assert second["superseded"] == []
    assert _status_by_id(memzia, "u", first["id"]) == STATUS_ACTIVE
    assert _status_by_id(memzia, "u", second["id"]) == STATUS_ACTIVE


def test_unrelated_fact_does_not_affect_existing(make_memzia):  # type: ignore[no-untyped-def]
    classifier = FakeClassifier(rule=lambda new, existing: "unrelated")
    memzia = make_memzia(classifier=classifier)

    first = memzia.remember("I drink coffee in the morning.", user_id="u")
    second = memzia.remember("My favourite colour is green.", user_id="u")

    assert second["superseded"] == []
    assert _status_by_id(memzia, "u", first["id"]) == STATUS_ACTIVE
    assert _status_by_id(memzia, "u", second["id"]) == STATUS_ACTIVE


def test_first_memory_has_no_candidates_to_classify(make_memzia):  # type: ignore[no-untyped-def]
    classifier = FakeClassifier(rule=lambda new, existing: "contradicts")
    memzia = make_memzia(classifier=classifier)

    result = memzia.remember("The only fact so far.", user_id="u")

    # Nothing to compare against, so the classifier is never called.
    assert result["superseded"] == []
    assert classifier.calls == []
    assert result["relationship"] == "unrelated"
