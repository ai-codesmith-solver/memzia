# Publishing to PyPI

Memzia publishes via **PyPI Trusted Publishing** (OIDC) — GitHub Actions proves
the release came from this repo, so **no API token or secret is stored anywhere**.
The `publish.yml` workflow runs automatically when a version tag (`v*`) is pushed.

## One-time setup (do this once)

1. **Create a PyPI account** at <https://pypi.org/account/register/> and verify
   your email. (You must do this yourself — accounts and passwords are never
   handled for you.)

2. **Add a "pending publisher"** at
   <https://pypi.org/manage/account/publishing/> → *Add a new pending publisher*,
   with these exact values:

   | Field | Value |
   |---|---|
   | PyPI Project Name | `memzia` |
   | Owner | `ai-codesmith-solver` |
   | Repository name | `memzia` |
   | Workflow name | `publish.yml` |
   | Environment name | *(leave blank)* |

   This tells PyPI to trust releases coming from this repo's `publish.yml`. The
   project is created automatically on the first successful publish.

That's the entire setup. No token to copy, nothing to paste into GitHub.

## Cutting a release

Each release is just a version tag. To publish `0.1.0`:

```bash
git tag v0.1.0
git push origin v0.1.0
```

Pushing the tag triggers `publish.yml`, which builds the sdist + wheel and
uploads them to PyPI over OIDC. Watch it under the repo's **Actions** tab. When
it's green:

```bash
pip install memzia
```

## For later versions

Bump `version` in `pyproject.toml` (and add a `CHANGELOG.md` section), commit,
then tag the new version (`git tag v0.2.0 && git push origin v0.2.0`). PyPI
rejects re-uploading a version that already exists, so always bump first.
