## What this changes

## Why

## Checklist

- [ ] `pytest tests/` passes with **no** `OPENAI_API_KEY` set
- [ ] `ruff check .` and `mypy src/memzia` are clean
- [ ] Any new store query that returns memory to a caller filters
      `status = 'active'` in the SQL itself (the core invariant)
- [ ] No secrets, `.env`, or `*.db` files are staged
- [ ] `CHANGELOG.md` updated under "Unreleased" if user-facing
