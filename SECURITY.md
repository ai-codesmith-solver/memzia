# Security Policy

## Reporting a vulnerability

Please report security vulnerabilities **privately**, not through a public
issue.

Email **ayushghosh605@gmail.com** with:

- a description of the issue,
- steps to reproduce,
- the affected version(s), and
- any suggested remediation.

You can expect an initial acknowledgement within a few business days. Please
allow a reasonable period for a fix to be prepared and released before any
public disclosure.

## Scope of particular interest

Because Memzia's core promise is lifecycle correctness, we treat the following
as security-relevant, not merely functional bugs:

- Any path by which a `superseded` or `tombstoned` memory becomes retrievable
  through `recall()` or is re-incorporated by `improve()`.
- Any way to make `forget()` fail to tombstone, or to resurrect a tombstoned
  record.
- Leakage of one user's or scope's memory into another's results.

## Secrets

Memzia never stores your OpenAI API key on disk. Keep it in an environment
variable or a `.env` file that is excluded from version control (the shipped
`.gitignore` already excludes `.env` and `*.db`).
