# Contributing to Memzia

Thanks for your interest in improving Memzia. This project's whole premise is
holding itself to a higher engineering bar than the tools it responds to, so the
contribution rules below are stricter than usual in a few specific places.

## Dev environment

Everything installs inside a virtual environment — never globally.

```bash
python -m venv .venv
source .venv/bin/activate        # macOS/Linux
.venv\Scripts\activate           # Windows
pip install -e ".[dev,langchain]"
pre-commit install
```

## The commands that must pass

```bash
make test        # pytest with NO OPENAI_API_KEY set — must pass offline
make lint        # ruff check + mypy src/memzia
```

`make test` runs the suite with the API key deliberately unset. If a test needs
a real LLM to be meaningful, it does not belong in `tests/` — it belongs in
`benchmark/`.

## Non-negotiable rules

1. **The active-status invariant.** Any store method that returns memory to a
   caller must filter `status = 'active'` in the SQL itself. `recall()` filters
   again in Python. Do not remove or weaken either layer.
2. **`forget()` has no LLM in its path.** It is a direct status mutation. Keep it
   that way.
3. **Never weaken a test to make it pass.** If a test looks wrong, say why in the
   PR rather than loosening it. The forced-retrieval-probe test in
   `test_forget.py` and the SQL-level test in `test_recall.py` are load-bearing.
4. **No secrets.** Never commit `.env`, `*.db`, or anything resembling an API
   key. `.gitignore` already excludes them; keep it that way.

## Submitting a PR

- Branch from `main`, keep the change focused.
- Update `CHANGELOG.md` under "Unreleased" for user-facing changes.
- Fill in the PR template checklist honestly.
