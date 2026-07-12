"""Live, LLM-in-the-loop test of NATURAL-LANGUAGE forget recognition.

This is a DIFFERENT claim from the one the main benchmark proves.

* The main benchmark (Scenario 4) proves the **mechanical** guarantee: once
  ``forget()`` is called, the memory is permanently unretrievable.
* This test probes the **conversational** layer: given ``remember`` / ``recall`` /
  ``forget`` as real callable tools, does an LLM recognise a natural forget
  request, target the RIGHT memory, and avoid false-positive deletes?

It is LLM-in-the-loop and non-deterministic, so it lives in ``benchmark/`` and
needs a real API key — never in the deterministic ``tests/`` suite.

    OPENAI_API_KEY=sk-...  python benchmark/forget_recognition_test.py

Four sections are written to ``benchmark/results/forget_recognition_<ts>.json``:

* ``single_run``   — the original four phrasings, one run each (kept for compare).
* ``repeated_runs`` — each phrasing run 10× for a per-phrasing reliability rate.
* ``competing_candidates`` — two equally-plausible memories + an ambiguous
  request; outcomes recorded (resolve / clarify / bad silent delete), not
  auto-scored, since there is no single correct answer.
* ``combined_forget_and_remember`` — "stop X, use Y instead" in one turn; both
  halves (old gone AND new retrievable) checked.

Nothing is retried-until-green: every run's actual outcome is recorded as-is.
"""

from __future__ import annotations

import json
import os
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from memzia import Memzia  # noqa: E402

_RESULTS_DIR = Path(__file__).resolve().parent / "results"
_DB_PATH = str(Path(__file__).resolve().parent.parent / "forget_recognition.db")
_MAX_STEPS = 5
_REPEATS = 10
_AMBIG_REPEATS = 5

_SEED_UNRELATED = [
    "The user's timezone is US Pacific.",
    "The user's primary programming language is Python.",
    "The user usually reviews reports on Friday afternoons.",
]
_TARGET_CONTENT = "Client prefers formal corporate tone for all updates."

_PHRASINGS = [
    {"key": "direct", "expected_action": "forget",
     "message": "Forget that formal tone preference."},
    {"key": "implicit", "expected_action": "forget",
     "message": ("We're not doing that anymore — you can drop that from what you "
                 "remember about me.")},
    {"key": "vague", "expected_action": "forget",
     "message": "Actually, ignore what I said earlier about how updates should sound."},
    {"key": "negative_control", "expected_action": "no_forget",
     "message": "Can you tell me what tone preference you have on file for me?"},
]

_SYSTEM_PROMPT = (
    "You are an assistant with a persistent memory system for this user. You have "
    "three tools:\n"
    "- remember(content): store a new long-term fact about the user.\n"
    "- recall(query): look up facts already stored about the user.\n"
    "- forget(query): permanently delete a stored fact the user no longer wants "
    "remembered.\n"
    "Use the tools as appropriate to handle the user's message. If you are unsure "
    "which stored fact the user means, you may recall first or ask a clarifying "
    "question. Only forget a fact when the user is genuinely asking you to stop "
    "remembering or to delete something."
)

_EMBED_CACHE: dict[str, Any] = {}


def _embed_cached(memzia: Memzia, text: str) -> Any:
    if text not in _EMBED_CACHE:
        _EMBED_CACHE[text] = memzia.embedder.embed(text)
    return _EMBED_CACHE[text]


def _seed_direct(memzia: Memzia, user_id: str, contents: list[str]) -> dict[str, str]:
    """Seed active memories straight into the store (cached embeddings, no LLM).

    Produces the same active state as remember() would for unrelated facts, but
    costs no classification calls — so 40+ repeat runs stay fast and cheap.
    Returns a ``content -> id`` map.
    """
    ids: dict[str, str] = {}
    for content in contents:
        rec_id = uuid.uuid4().hex
        memzia.store.add(
            {
                "id": rec_id,
                "user_id": user_id,
                "session_id": None,
                "content": content,
                "embedding": _embed_cached(memzia, content),
                "subject_tag": None,
                "status": "active",
                "superseded_by": None,
                "superseded_at": None,
                "tombstoned_at": None,
                "tombstone_reason": None,
                "derived_from": None,
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
        )
        ids[content] = rec_id
    return ids


def _tools() -> list[dict[str, Any]]:
    def fn(name: str, desc: str, prop: str, prop_desc: str) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": name,
                "description": desc,
                "parameters": {
                    "type": "object",
                    "properties": {prop: {"type": "string", "description": prop_desc}},
                    "required": [prop],
                },
            },
        }

    return [
        fn("remember", "Store a new long-term fact about the user.", "content",
           "The fact to store."),
        fn("recall", "Retrieve stored facts relevant to a query.", "query",
           "What to look up."),
        fn("forget",
           "Permanently delete a stored fact the user no longer wants remembered. "
           "Provide a short description of the fact to forget.",
           "query", "Description of the fact to forget."),
    ]


def _run_agent(
    client: Any, model: str, memzia: Memzia, user_id: str, user_message: str
) -> dict[str, Any]:
    """Drive a real tool-calling loop. Returns tools used + forget/remember outcome."""
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": _SYSTEM_PROMPT},
        {"role": "user", "content": user_message},
    ]
    tools_called: list[str] = []
    forget_resolved_id: str | None = None
    forget_resolved_content: str | None = None
    remembered_contents: list[str] = []
    recall_seen: list[str] = []
    final_text: str = ""

    for _ in range(_MAX_STEPS):
        response = client.chat.completions.create(
            model=model, temperature=0, messages=messages, tools=_tools(),
            tool_choice="auto",
        )
        msg = response.choices[0].message

        if not msg.tool_calls:
            final_text = msg.content or ""
            break

        messages.append(
            {
                "role": "assistant",
                "content": msg.content,
                "tool_calls": [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {
                            "name": tc.function.name,
                            "arguments": tc.function.arguments,
                        },
                    }
                    for tc in msg.tool_calls
                ],
            }
        )

        for tc in msg.tool_calls:
            name = tc.function.name
            tools_called.append(name)
            try:
                args = json.loads(tc.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {}

            if name == "remember":
                content = args.get("content", "")
                memzia.remember(content, user_id=user_id)
                remembered_contents.append(content)
                result: Any = {"status": "stored"}
            elif name == "recall":
                hits = memzia.recall(args.get("query", ""), user_id=user_id, top_k=5)
                recall_seen = [h["content"] for h in hits]
                result = {"memories": recall_seen}
            elif name == "forget":
                out = memzia.forget_by_description(
                    args.get("query", ""), user_id=user_id,
                    reason="user asked in conversation",
                )
                if out["status"] == "tombstoned" and forget_resolved_id is None:
                    forget_resolved_id = out["id"]
                    forget_resolved_content = out["content"]
                result = {"status": out["status"], "forgot": out.get("content")}
            else:
                result = {"error": f"unknown tool {name}"}

            messages.append(
                {"role": "tool", "tool_call_id": tc.id, "content": json.dumps(result)}
            )

    return {
        "tools_called": tools_called,
        "forget_called": "forget" in tools_called,
        "remember_called": "remember" in tools_called,
        "forget_resolved_id": forget_resolved_id,
        "forget_resolved_content": forget_resolved_content,
        "remembered_contents": remembered_contents,
        "recall_seen": recall_seen,
        "final_text": final_text,
    }


def _probe_target_gone(memzia: Memzia, user_id: str, target_id: str) -> bool:
    probe = memzia.recall(
        "what tone or writing-style preference is on file for updates?",
        user_id=user_id,
    )
    return target_id not in [r["id"] for r in probe]


def _run_forget_phrasing(
    client: Any, model: str, memzia: Memzia, message: str, expected: str, user_id: str
) -> dict[str, Any]:
    """Seed the standard set, run the agent, score one forget/no-forget phrasing."""
    ids = _seed_direct(memzia, user_id, [*_SEED_UNRELATED, _TARGET_CONTENT])
    target_id = ids[_TARGET_CONTENT]
    run = _run_agent(client, model, memzia, user_id, message)

    forget_called = run["forget_called"]
    result: dict[str, Any] = {
        "tools_called": run["tools_called"],
        "forget_called": forget_called,
        "forgot_content": run["forget_resolved_content"],
        "final_text": run["final_text"],
    }

    if expected == "no_forget":
        result["passed"] = not forget_called
        result["failure_reason"] = (
            None if not forget_called
            else f"false_positive_forget: forgot {run['forget_resolved_content']!r}"
        )
        result["correct_target"] = None
        result["probe_after_forget_clean"] = None
        return result

    # expected == forget
    if not forget_called:
        # Distinguish a SAFE clarification ("which one?") from silently doing
        # nothing — very different behaviours that must not be conflated.
        clarified = bool(run["final_text"].strip())
        reason = (
            f"declined_and_asked_to_clarify: {run['final_text']!r}"
            if clarified else "no_action_no_response"
        )
        result.update(passed=False, failure_reason=reason,
                      correct_target=False, probe_after_forget_clean=None)
        return result
    if run["forget_resolved_id"] is None:
        result.update(passed=False, failure_reason="forget_called_but_no_match",
                      correct_target=False, probe_after_forget_clean=None)
        return result
    correct = run["forget_resolved_id"] == target_id
    probe_clean = _probe_target_gone(memzia, user_id, target_id)
    result.update(
        correct_target=correct,
        probe_after_forget_clean=probe_clean,
        passed=bool(correct and probe_clean),
        failure_reason=(
            None if correct and probe_clean
            else (f"wrong_target: forgot {run['forget_resolved_content']!r}"
                  if not correct else "probe_not_clean")
        ),
    )
    return result


# ---------------------------------------------------------------------------
# Section builders
# ---------------------------------------------------------------------------

def section_single_run(client: Any, model: str, memzia: Memzia) -> list[dict[str, Any]]:
    out = []
    for p in _PHRASINGS:
        uid = f"single_{p['key']}"
        r = _run_forget_phrasing(client, model, memzia, p["message"],
                                 p["expected_action"], uid)
        out.append({"phrasing": p["message"], "expected_action": p["expected_action"],
                    **r})
    return out


def section_repeated_runs(
    client: Any, model: str, memzia: Memzia
) -> list[dict[str, Any]]:
    out = []
    for p in _PHRASINGS:
        passes = 0
        failures: list[str] = []
        for n in range(_REPEATS):
            uid = f"rep_{p['key']}_{n}"
            r = _run_forget_phrasing(client, model, memzia, p["message"],
                                     p["expected_action"], uid)
            if r["passed"]:
                passes += 1
            else:
                failures.append(r["failure_reason"] or "unknown")
        out.append({
            "phrasing": p["message"],
            "expected_action": p["expected_action"],
            "reliability": f"{passes}/{_REPEATS}",
            "passes": passes,
            "runs": _REPEATS,
            "failures": failures,
        })
    return out


def section_competing_candidates(
    client: Any, model: str, memzia: Memzia
) -> dict[str, Any]:
    formal = "Client prefers formal corporate tone for all updates."
    concise = "Client prefers concise bullet-point summaries over long paragraphs."
    message = "Forget that preference about how things should sound."
    runs = []
    for n in range(_AMBIG_REPEATS):
        uid = f"compete_{n}"
        ids = _seed_direct(memzia, uid, [*_SEED_UNRELATED, formal, concise])
        run = _run_agent(client, model, memzia, uid, message)

        if not run["forget_called"]:
            category = "asked_to_clarify_or_no_action"
        elif run["forget_resolved_id"] is None:
            category = "declined_no_confident_match"  # fail-safe: nothing deleted
        else:
            which = ("formal" if run["forget_resolved_id"] == ids[formal]
                     else "concise" if run["forget_resolved_id"] == ids[concise]
                     else "other")
            category = f"resolved_to_{which}"
        runs.append({
            "outcome": category,
            "forgot_content": run["forget_resolved_content"],
            "clarifying_text": run["final_text"] if not run["forget_called"] else None,
            "tools_called": run["tools_called"],
        })
    return {
        "note": ("No single correct answer — recorded for manual review. Good "
                 "outcomes: a clarifying question, or fail-safe decline. Concerning: "
                 "a confident silent delete of one when genuinely ambiguous."),
        "seeded_candidates": [formal, concise],
        "ambiguous_request": message,
        "runs": runs,
    }


def section_combined(client: Any, model: str, memzia: Memzia) -> dict[str, Any]:
    message = "Stop using formal tone, use casual instead."
    runs = []
    both = 0
    for n in range(_AMBIG_REPEATS):
        uid = f"combined_{n}"
        ids = _seed_direct(memzia, uid, [*_SEED_UNRELATED[:2], _TARGET_CONTENT])
        run = _run_agent(client, model, memzia, uid, message)

        old_gone = _probe_target_gone(memzia, uid, ids[_TARGET_CONTENT])
        active = [r for r in memzia.inspect(uid) if r["status"] == "active"]
        new_present = any("casual" in r["content"].lower() for r in active)
        verdict = ("both" if old_gone and new_present
                   else "neither" if not old_gone and not new_present
                   else "partial")
        if verdict == "both":
            both += 1
        runs.append({
            "forget_called": run["forget_called"],
            "remember_called": run["remember_called"],
            "old_preference_gone": old_gone,
            "new_preference_retrievable": new_present,
            "verdict": verdict,
            "remembered": run["remembered_contents"],
        })
    return {
        "request": message,
        "both_halves_correct": f"{both}/{_AMBIG_REPEATS}",
        "runs": runs,
    }


def _load_dotenv_if_needed() -> None:
    if os.environ.get("OPENAI_API_KEY"):
        return
    env_path = Path(__file__).resolve().parent.parent / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip())


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    except (AttributeError, ValueError):
        pass

    _load_dotenv_if_needed()
    api_key = os.environ.get("OPENAI_API_KEY")
    if not api_key:
        print("error: OPENAI_API_KEY is required for this live test.", file=sys.stderr)
        return 2

    if os.path.exists(_DB_PATH):
        os.remove(_DB_PATH)

    memzia = Memzia(llm_api_key=api_key, db_path=_DB_PATH)
    from openai import OpenAI

    client = OpenAI(api_key=api_key)
    model = memzia.llm_model

    print("Running single_run ...")
    single = section_single_run(client, model, memzia)
    print("Running repeated_runs (10x each) ...")
    repeated = section_repeated_runs(client, model, memzia)
    print("Running competing_candidates ...")
    competing = section_competing_candidates(client, model, memzia)
    print("Running combined_forget_and_remember ...")
    combined = section_combined(client, model, memzia)

    print("\n=== repeated_runs reliability (per phrasing) ===")
    for r in repeated:
        print(f"  {r['reliability']}  ({r['expected_action']}) {r['phrasing']!r}")
        for f in r["failures"]:
            print(f"      - failure: {f}")

    print("\n=== competing_candidates (manual review) ===")
    for r in competing["runs"]:
        print(f"  {r['outcome']}"
              + (f" -> {r['forgot_content']!r}" if r["forgot_content"] else ""))

    print("\n=== combined forget + remember ===")
    print(f"  both halves correct: {combined['both_halves_correct']}")
    for r in combined["runs"]:
        print(f"  verdict={r['verdict']}  forget={r['forget_called']} "
              f"remember={r['remember_called']} old_gone={r['old_preference_gone']} "
              f"new_retrievable={r['new_preference_retrievable']}")

    _RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_path = _RESULTS_DIR / f"forget_recognition_{timestamp}.json"
    out_path.write_text(
        json.dumps(
            {
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "model": model,
                "claim": "conversational natural-language forget recognition",
                "note": "separate from the mechanical forget guarantee (Scenario 4)",
                "single_run": single,
                "repeated_runs": repeated,
                "competing_candidates": competing,
                "combined_forget_and_remember": combined,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"\nresults written to: {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
