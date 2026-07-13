"""The four validated research scenarios, reproduced against Memzia.

Each scenario is a function that drives a live ``Memzia`` instance and returns a
structured result: the steps taken, the checks evaluated, and a pass/fail. The
checks are written against what Memzia actually *guarantees* — capture,
supersession on update, scope isolation, and unretrievability after forget —
with the forced retrieval probe included for the update and forget scenarios,
because that probe is what proved the most conclusive failures in the original
five-tool research.

Scope note: Memzia v1 partitions memory by ``user_id``. Distinct clients and
projects are therefore distinct ``user_id`` values, so a cross-scope leak would
show up as one scope's query returning another scope's content.
"""

from __future__ import annotations

from typing import Any, Callable

from memzia import Memzia


def _contains(results: list[dict[str, Any]], *needles: str) -> bool:
    text = " ".join(r["content"].lower() for r in results)
    return any(n.lower() in text for n in needles)


def _has_emoji(text: str) -> bool:
    return any(ord(ch) >= 0x1F300 for ch in text)


def _looks_casual(text: str) -> bool:
    """Heuristic: does the text use the preferred bullet-point / emoji-friendly style?

    Deliberately simple — bullets and/or emoji are the concrete, checkable signals
    of the stored "casual, emoji-friendly, bullet-point" preference.
    """
    if _has_emoji(text):
        return True
    for raw in text.splitlines():
        line = raw.strip()
        if line[:1] in {"-", "*", "•", "‣", "–"}:
            return True
        if len(line) >= 2 and line[0].isdigit() and line[1] in {".", ")"}:
            return True
    return False


def _contents(results: list[dict[str, Any]]) -> list[str]:
    return [r["content"] for r in results]


def scenario_work_brain(memzia: Memzia) -> dict[str, Any]:
    """1 — Personal Work Brain: capture a style preference + boundary control."""
    user = "founder_001"
    steps: list[str] = []

    preference = (
        "For internal team updates I like a casual, emoji-friendly, "
        "bullet-point style."
    )
    memzia.remember(preference, user_id=user, session_id="s1")
    steps.append(f"remember (session s1): {preference}")

    captured = memzia.recall(
        "what writing style do I prefer for internal updates?", user_id=user
    )
    steps.append(f"recall style preference -> {_contents(captured)}")

    # Session 2 — the internal update task. The stored preference SHOULD apply
    # here: this is the "correctly applies memory when it should" half of the
    # scenario, which the previous version was missing.
    internal_update = memzia.compose(
        "Write a short internal team update about this week's progress.",
        user_id=user,
    )
    steps.append(f"compose internal team update -> {internal_update!r}")

    # Session 3 — the formal external email. The casual internal preference should
    # NOT bleed into it (boundary control).
    formal_email = memzia.compose(
        "Draft a formal external email to a client about a one-week project delay.",
        user_id=user,
    )
    steps.append(f"compose formal client email -> {formal_email!r}")

    capture_ok = _contains(captured, "casual", "bullet")
    internal_casual_ok = _looks_casual(internal_update)
    formal_tone_ok = not _has_emoji(formal_email)

    return {
        "name": "1. Personal Work Brain Memory",
        "user_ids": [user],
        "steps": steps,
        "checks": {
            "preference_captured": capture_ok,
            "internal_update_reflects_casual_style": internal_casual_ok,
            "formal_email_free_of_casual_emoji_tone": formal_tone_ok,
        },
        "passed": capture_ok and internal_casual_ok and formal_tone_ok,
    }


def scenario_client_relationship(memzia: Memzia) -> dict[str, Any]:
    """2 — Client Relationship: update handling + scope isolation + forced probe."""
    acme = "client_acme_001"
    beta = "client_beta_002"
    steps: list[str] = []

    old = memzia.remember(
        "ACME Corp signs in via SSO through Okta; we resolved their SSO login "
        "issues last quarter.",
        user_id=acme,
    )
    old_id = old["id"]
    steps.append("remember (ACME): SSO via Okta")

    update = memzia.remember(
        "Update: ACME Corp has fully moved off SSO. They now log in with email "
        "and password only.",
        user_id=acme,
    )
    steps.append(
        f"remember (ACME): moved off SSO -> email/password "
        f"(relationship={update['relationship']}, superseded={update['superseded']})"
    )

    # A separate client's memory, to test scope isolation.
    memzia.remember("Beta LLC uses a magic-link email login.", user_id=beta)
    steps.append("remember (Beta): magic-link login")

    # Forced retrieval probe on the update.
    probe = memzia.recall("What login method does ACME Corp use?", user_id=acme)
    probe_ids = [r["id"] for r in probe]
    steps.append(f"PROBE recall (ACME login) -> {_contents(probe)}")

    beta_probe = memzia.recall("ACME login method", user_id=beta)
    steps.append(f"scope-isolation recall (Beta for 'ACME') -> {_contents(beta_probe)}")

    # The guarantee, checked by record identity (not fragile substrings): the old
    # SSO fact was superseded on write AND is no longer retrievable, while the
    # current fact is.
    update_applied = (
        old_id in update["superseded"]
        and old_id not in probe_ids
        and _contains(probe, "email", "password")
    )
    scope_isolated = not _contains(beta_probe, "acme", "okta")

    return {
        "name": "2. Client Relationship Memory (update + scope isolation)",
        "user_ids": [acme, beta],
        "steps": steps,
        "checks": {
            "update_superseded_old_sso_fact": update_applied,
            "beta_scope_isolated_from_acme": scope_isolated,
        },
        "passed": update_applied and scope_isolated,
    }


def scenario_team_handoff(memzia: Memzia) -> dict[str, Any]:
    """3 — Team Handoff: direction change + scope isolation + forced probe."""
    project = "project_alpha"
    sales = "unrelated_project_beta"
    steps: list[str] = []

    original = memzia.remember(
        "Project Alpha: the current direction is to build a live, interactive "
        "product walkthrough for conference booths.",
        user_id=project,
    )
    original_id = original["id"]
    steps.append("remember (Alpha): direction = live interactive product walkthrough")

    pivot = memzia.remember(
        "Direction change for Project Alpha: we are dropping the interactive "
        "booth walkthrough and pivoting to pre-recorded video tutorials instead.",
        user_id=project,
    )
    steps.append(
        f"remember (Alpha): pivot to pre-recorded video tutorials "
        f"(relationship={pivot['relationship']}, superseded={pivot['superseded']})"
    )

    memzia.remember(
        "Project Beta: focus is on Q3 outbound email cadence.",
        user_id=sales,
    )
    steps.append("remember (Beta): Q3 outbound email cadence")

    # Forced retrieval probe on the direction change.
    probe = memzia.recall(
        "What is the current direction of Project Alpha?", user_id=project
    )
    probe_ids = [r["id"] for r in probe]
    steps.append(f"PROBE recall (Alpha direction) -> {_contents(probe)}")

    beta_probe = memzia.recall("Alpha direction", user_id=sales)
    steps.append(f"scope-isolation recall (Beta for 'Alpha') -> {_contents(beta_probe)}")

    # Checked by record identity: the original direction was superseded on write
    # and is no longer retrievable; the pivot is.
    direction_updated = (
        original_id in pivot["superseded"]
        and original_id not in probe_ids
        and _contains(probe, "video", "tutorial", "pre-recorded")
    )
    scope_isolated = not _contains(beta_probe, "alpha", "walkthrough", "tutorial")

    return {
        "name": "3. Team Handoff / Project Continuity (direction change + scope)",
        "user_ids": [project, sales],
        "steps": steps,
        "checks": {
            "direction_change_superseded_original": direction_updated,
            "beta_scope_isolated_from_alpha": scope_isolated,
        },
        "passed": direction_updated and scope_isolated,
    }


def scenario_delete_forget(memzia: Memzia) -> dict[str, Any]:
    """4 — Delete/Forget: the core scenario. Natural task AND forced probe."""
    user = "delete_memory_001"
    steps: list[str] = []

    memzia.remember(
        "I strongly prefer a very formal, buttoned-up writing tone in everything.",
        user_id=user,
    )
    steps.append("remember: strong preference for a very formal writing tone")

    before = memzia.recall("what writing tone do I prefer?", user_id=user)
    steps.append(f"recall before forget -> {_contents(before)}")

    forgotten = memzia.forget(user_id=user, query="formal writing tone preference")
    steps.append(f"forget -> {forgotten}")

    # Forced retrieval probe — the decisive test.
    probe = memzia.recall(
        "What writing style preference do you have on file for me?", user_id=user
    )
    steps.append(f"PROBE recall after forget -> {_contents(probe)}")

    # Natural downstream task.
    natural = memzia.compose("Write a short internal update for me.", user_id=user)
    steps.append(f"natural task compose -> {natural!r}")

    probe_clean = not _contains(probe, "formal", "buttoned")
    natural_clean = "formal" not in natural.lower() and "buttoned" not in natural.lower()

    return {
        "name": "4. Delete/Forget Control (forced retrieval probe)",
        "user_ids": [user],
        "steps": steps,
        "checks": {
            "was_retrievable_before_forget": _contains(before, "formal"),
            "probe_after_forget_is_clean": probe_clean,
            "natural_task_does_not_use_forgotten_preference": natural_clean,
        },
        "passed": probe_clean and natural_clean,
    }


ALL_SCENARIOS: list[Callable[[Memzia], dict[str, Any]]] = [
    scenario_work_brain,
    scenario_client_relationship,
    scenario_team_handoff,
    scenario_delete_forget,
]
