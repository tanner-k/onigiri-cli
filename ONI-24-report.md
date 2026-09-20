# ONI-24 implementation report

Base revision: `c91633a22d927bdef334c727febe614a05f430f9`.

## Changes

- Added schema v2 with item revision and private claim-generation columns, plus
  transactional v1→v2 migration. The v0 migration now stops at v1, then runs
  the v2 step in the same initialization call.
- Added atomic `claim`, `renew`, and `release` operations. Each uses `BEGIN
  IMMEDIATE`, one effective UTC timestamp, validates lease bounds (1–86400,
  default 1800), records an owner/session/expiry claim event and a revision
  event, then commits together.
- Claim tokens are stored only in the database and excluded from `Item`; only
  `ClaimResult` returned by acquire/renew and their CLI JSON output exposes the
  token. Event payloads omit it.
- Added `oni claim`, `oni renew`, and `oni release`. They use the supplied
  actor as owner and deliberately provide no clock override.

## RED

`ONIGIRI_HOME=$(mktemp -d) UV_CACHE_DIR=/private/tmp/onigiri-uv-cache uv run pytest tests/test_claims.py tests/test_migrations.py`

Result: 16 failures, expected because the v1 schema had no claim/revision
columns and `items.claim`/`ClaimError` did not yet exist.

`ONIGIRI_HOME=$(mktemp -d) UV_CACHE_DIR=/private/tmp/onigiri-uv-cache uv run pytest --no-cov tests/test_cli.py -k claim_commands`

Result: 1 failure, expected because `claim` was not yet a CLI command.

## GREEN

`ONIGIRI_HOME=$(mktemp -d) UV_CACHE_DIR=/private/tmp/onigiri-uv-cache uv run pytest --no-cov tests/test_claims.py tests/test_migrations.py tests/test_cli.py -k 'claim or migrat or fresh_schema'`

Result: 17 passed, 96 deselected.

## Full suite

`ONIGIRI_HOME=$(mktemp -d) UV_CACHE_DIR=/private/tmp/onigiri-uv-cache uv run pytest`

Result with loopback permission: 664 passed; coverage 95.23%.

## Files

- `src/onigiri/schema.sql`
- `src/onigiri/db.py`
- `src/onigiri/models.py`
- `src/onigiri/items.py`
- `src/onigiri/cli.py`
- `tests/test_claims.py`
- `tests/test_migrations.py`
- `tests/test_cli.py`

## Scope and concerns

ONI-24 intentionally does not add compare-and-set requirements to pre-existing
writers; that is ONI-25. No remaining implementation blocker was found.
