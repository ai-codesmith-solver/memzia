"""Run the four research scenarios against a live Memzia instance.

This is the ONE part of the project that hits a real LLM. It requires
``OPENAI_API_KEY`` (read from the environment, or from a local ``.env`` file as a
convenience). Results — including the actual retrieved content at each step — are
written to ``benchmark/results/`` so they are inspectable, not just a boolean.

    OPENAI_API_KEY=sk-...  python benchmark/run_benchmark.py
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

# Make ``scenarios`` importable whether run as a module or a script.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from memzia import Memzia  # noqa: E402
from scenarios import ALL_SCENARIOS  # noqa: E402

_RESULTS_DIR = Path(__file__).resolve().parent / "results"
_DB_PATH = str(Path(__file__).resolve().parent.parent / "benchmark_memzia.db")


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
    # Composed answers can contain emoji; make stdout robust on consoles whose
    # default encoding (e.g. Windows cp1252) cannot represent them.
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    except (AttributeError, ValueError):
        pass

    _load_dotenv_if_needed()
    api_key = os.environ.get("OPENAI_API_KEY")
    if not api_key:
        print(
            "error: OPENAI_API_KEY is required to run the benchmark (set it in the "
            "environment or a .env file).",
            file=sys.stderr,
        )
        return 2

    # Start from a clean ledger so the run is reproducible.
    if os.path.exists(_DB_PATH):
        os.remove(_DB_PATH)

    memzia = Memzia(llm_api_key=api_key, db_path=_DB_PATH)

    results = []
    for scenario_fn in ALL_SCENARIOS:
        result = scenario_fn(memzia)
        results.append(result)
        status = "PASS" if result["passed"] else "FAIL"
        print(f"\n=== [{status}] {result['name']} ===")
        for step in result["steps"]:
            print(f"  - {step}")
        for check, ok in result["checks"].items():
            print(f"    check {check}: {'ok' if ok else 'FAILED'}")

    overall = all(r["passed"] for r in results)
    _RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_path = _RESULTS_DIR / f"benchmark_{timestamp}.json"
    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "db_path": _DB_PATH,
        "overall_passed": overall,
        "scenarios": results,
    }
    out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    print(f"\n{'ALL SCENARIOS PASSED' if overall else 'SOME SCENARIOS FAILED'}")
    print(f"results written to: {out_path}")
    print(f"ledger left at: {_DB_PATH} (inspect with: memzia inspect --db {_DB_PATH} --user <id>)")
    return 0 if overall else 1


if __name__ == "__main__":
    raise SystemExit(main())
