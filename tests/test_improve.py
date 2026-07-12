"""improve(): merges, tombstone exclusion, and the 2+-source guard rule."""

from __future__ import annotations

from conftest import FakeClassifier, FakeEnricher
from memzia.enrich import EnrichmentProposal, Synthesis
from memzia.ledger import STATUS_SUPERSEDED


def _statuses(memzia, user):  # type: ignore[no-untyped-def]
    return {r["id"]: r["status"] for r in memzia.inspect(user)}


def test_merge_creates_derived_and_supersedes_sources(make_memzia):  # type: ignore[no-untyped-def]
    ids: dict[str, str] = {}

    def proposal_fn(memories):  # type: ignore[no-untyped-def]
        # Merge the two source memories into one derived statement.
        source_ids = [m["id"] for m in memories]
        return EnrichmentProposal(
            syntheses=[
                Synthesis(
                    content="User prefers concise written communication.",
                    source_ids=source_ids,
                    kind="merge",
                )
            ]
        )

    enricher = FakeEnricher(proposal_fn=proposal_fn)
    memzia = make_memzia(classifier=FakeClassifier(), enricher=enricher)

    a = memzia.remember("I like short emails.", user_id="u")
    b = memzia.remember("Keep messages brief please.", user_id="u")
    ids["a"], ids["b"] = a["id"], b["id"]

    result = memzia.improve(user_id="u")

    assert len(result["merged"]) == 1
    derived = result["merged"][0]
    assert set(derived["derived_from"]) == {ids["a"], ids["b"]}

    statuses = _statuses(memzia, "u")
    assert statuses[ids["a"]] == STATUS_SUPERSEDED
    assert statuses[ids["b"]] == STATUS_SUPERSEDED
    # The new derived memory is active and carries derived_from.
    derived_record = next(
        r for r in memzia.inspect("u") if r["id"] == derived["id"]
    )
    assert derived_record["status"] == "active"
    assert set(derived_record["derived_from"]) == {ids["a"], ids["b"]}


def test_guard_rejects_single_source_derived(make_memzia):  # type: ignore[no-untyped-def]
    """A derived memory built from ONE source must be rejected, never stored."""

    def proposal_fn(memories):  # type: ignore[no-untyped-def]
        one = memories[0]["id"]
        return EnrichmentProposal(
            syntheses=[
                Synthesis(
                    content="A restatement of a single memory.",
                    source_ids=[one],
                    kind="derived",
                )
            ]
        )

    enricher = FakeEnricher(proposal_fn=proposal_fn)
    memzia = make_memzia(classifier=FakeClassifier(), enricher=enricher)
    memzia.remember("The only memory on this subject.", user_id="u")

    result = memzia.improve(user_id="u")

    assert result["derived"] == []
    assert result["merged"] == []
    assert len(result["rejected"]) == 1
    assert "2+" in result["rejected"][0]["reason"]
    # No derived memory was stored: still exactly one record, still active.
    records = memzia.inspect("u")
    assert len(records) == 1
    assert records[0]["status"] == "active"


def test_guard_rejects_when_only_one_source_is_valid(make_memzia):  # type: ignore[no-untyped-def]
    """Two ids listed, but one is bogus -> fewer than 2 valid -> rejected."""

    def proposal_fn(memories):  # type: ignore[no-untyped-def]
        real = memories[0]["id"]
        return EnrichmentProposal(
            syntheses=[
                Synthesis(
                    content="Derived from one real and one bogus id.",
                    source_ids=[real, "bogus-id-not-in-batch"],
                    kind="derived",
                )
            ]
        )

    enricher = FakeEnricher(proposal_fn=proposal_fn)
    memzia = make_memzia(classifier=FakeClassifier(), enricher=enricher)
    memzia.remember("Real memory.", user_id="u")

    result = memzia.improve(user_id="u")
    assert result["derived"] == []
    assert len(result["rejected"]) == 1


def test_tombstoned_record_excluded_from_improve_batch(make_memzia):  # type: ignore[no-untyped-def]
    """A tombstoned memory must never enter improve()'s input set."""
    enricher = FakeEnricher()  # proposes nothing; we only inspect the batch it saw
    memzia = make_memzia(classifier=FakeClassifier(), enricher=enricher)

    keep = memzia.remember("Keep this active memory.", user_id="u")
    drop = memzia.remember("This one will be forgotten.", user_id="u")
    memzia.forget(user_id="u", memory_id=drop["id"])

    memzia.improve(user_id="u")

    assert len(enricher.seen_batches) == 1
    seen_ids = {m["id"] for m in enricher.seen_batches[0]}
    assert keep["id"] in seen_ids
    assert drop["id"] not in seen_ids


def test_improve_bridges_session_to_permanent(make_memzia):  # type: ignore[no-untyped-def]
    memzia = make_memzia(classifier=FakeClassifier(), enricher=FakeEnricher())
    stored = memzia.remember(
        "Session-scoped fact.", user_id="u", session_id="s1"
    )

    result = memzia.improve(user_id="u", session_id="s1")

    assert stored["id"] in result["bridged"]
    record = next(r for r in memzia.inspect("u") if r["id"] == stored["id"])
    assert record["session_id"] is None  # promoted to permanent scope
