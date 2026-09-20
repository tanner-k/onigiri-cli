# ONI-30 report

## Changes

- Restored `oni doctor` as a read-only command. It bypasses `config.db_path()`,
  `db.connect()`, `init_schema()`, and migration so inspection cannot create or
  change the configured store.
- Added installation, package, checkout, store/schema/permission, and managed
  repository diagnostics. Repository identities strip URL credentials and query
  strings before output.
- Added isolated-store coverage for missing, older, newer, inaccessible, and
  credential-bearing repository cases. The legacy help test now only asserts
  that removed voice capture remains absent.

## TDD and validation

RED (expected failure because the command did not exist):

```text
ONIGIRI_HOME=$(mktemp -d) UV_CACHE_DIR=/private/tmp/onigiri-uv-cache uv run pytest --no-cov tests/test_diagnostics.py
1 failed: argument cmd: invalid choice: 'doctor'
```

Focused GREEN:

```text
ONIGIRI_HOME=$(mktemp -d) UV_CACHE_DIR=/private/tmp/onigiri-uv-cache uv run pytest --no-cov tests/test_diagnostics.py tests/test_cli.py tests/test_config.py
114 passed in 1.30s
```

Final suite (loopback permission was required for the existing ICS server tests):

```text
ONIGIRI_HOME=$(mktemp -d) UV_CACHE_DIR=/private/tmp/onigiri-uv-cache uv run pytest
705 passed in 12.78s; total coverage 93.48%
```

## Files and commit

- `src/onigiri/cli.py`
- `src/onigiri/diagnostics.py`
- `tests/test_cli.py`
- `tests/test_diagnostics.py`

Commit: `9c69a2c7b26db6ba1a754c9f4cf934ef3cb2ffbc` (`feat: add read-only installation diagnostics`).

## Concerns

Superseded by the review remediation below.

## Review remediation

Changes:

- Separate the running invocation and loaded package from the `PATH` candidate.
  The candidate version is `null` unless proven without executing it, and
  `matches_invocation` reports a path mismatch directly.
- Report a checkout only when the loaded package is the checkout's
  `src/onigiri` directory and the candidate has `.git`; a wheel install now
  reports no checkout.
- Remove query strings and fragments from every URL remote, including
  `file:` URLs, before emitting identity.
- Add repository `readable`, `writable`, and `accessible` facts, and mark an
  inaccessible directory accordingly. `repositories_status` explicitly says
  when a noncurrent schema prevents inspection.

RED (isolated temporary ONIGIRI_HOME):

```text
ONIGIRI_HOME=$(mktemp -d) UV_CACHE_DIR=/private/tmp/onigiri-uv-cache uv run pytest --no-cov tests/test_diagnostics.py
6 failed, 5 passed in 0.32s
```

GREEN:

```text
ONIGIRI_HOME=$(mktemp -d) UV_CACHE_DIR=/private/tmp/onigiri-uv-cache uv run pytest --no-cov tests/test_diagnostics.py tests/test_cli.py tests/test_config.py
121 passed in 1.26s
```

Focused diagnostics confirmation:

```text
ONIGIRI_HOME=$(mktemp -d) UV_CACHE_DIR=/private/tmp/onigiri-uv-cache uv run pytest --no-cov tests/test_diagnostics.py
12 passed in 0.08s
```

Full suite (same isolated store; loopback permission enabled for existing ICS
server tests):

```text
ONIGIRI_HOME=$(mktemp -d) UV_CACHE_DIR=/private/tmp/onigiri-uv-cache uv run pytest
712 passed in 12.48s; total coverage 93.36%
```

Files committed:

- `src/onigiri/diagnostics.py`
- `tests/test_diagnostics.py`

Commit: `b3cf553df094878f378e22ed394bfe81a1ca4283` (`fix: clarify doctor installation diagnostics`).

## ONI-30 follow-up

Changes:

- Preserve custom ports and bracketed IPv6 authority syntax while removing URL
  userinfo.
- Strip query strings and fragments from credential-bearing SCP-style remotes.
- Add regressions for HTTPS custom ports, bracketed IPv6 with port, and SCP-style
  credentials and suffixes.

RED (isolated temporary ONIGIRI_HOME):

```text
UV_CACHE_DIR=/private/tmp/oni30-uv-cache ONIGIRI_HOME="/private/tmp/oni30-red-$PPID" uv run pytest -q tests/test_diagnostics.py --no-cov
3 failed, 12 passed in 0.54s
```

The three failures were the new custom-port, bracketed-IPv6, and SCP-style
redaction expectations.

GREEN:

```text
UV_CACHE_DIR=/private/tmp/oni30-uv-cache ONIGIRI_HOME="/private/tmp/oni30-green-$PPID" uv run pytest -q tests/test_diagnostics.py --no-cov
...............                                                          [100%]
```

Files committed:

- `src/onigiri/diagnostics.py`
- `tests/test_diagnostics.py`

Commit: `633c357` (`Fix diagnostic remote redaction ports`).

Concerns: none identified in the focused scope.
