# Remote MCP compatibility report — 2026-12-10

ONI-189 through ONI-192. Worktree: `codex/mcp-contract`, clean-core base `6a9c27c0188745b6bc9421f2137ba925cbfecf8c`. This report covers compatibility and contract preparation, not public deployment acceptance.

## Observed runtime

| Component | Observed value |
|---|---|
| Probe interpreter | CPython 3.12.13, macOS arm64 |
| Core distribution/import | `onigiri-cli==0.1.0` / `onigiri` |
| Core schema | 4 |
| FastMCP / fastmcp-slim | 4.2.8 / 4.2.8 |
| MCP SDK | 2.3.0 |
| Pydantic | 2.14.4 |
| FastAPI / Starlette | 0.167.0 / 1.10.0 |
| HTTP client | httpx2 2.18.1 |
| Installed `oni` | onigiri-cli 0.1.0 on Python 3.13.12 |
| Installed store diagnostic | schema 4, current |
| Installed app bundle | io.onigiri.desktop, short/build version 0.1.0 |

The installed CLI's `items.py`, `db.py`, `models.py`, `query.py`, `search.py` and `docs.py` hashes match the clean worktree. The native app version was read from its bundle metadata; this does not establish its bundled source parity or exercise its GUI. The service will receive the tested non-editable core build. The core's project dependency list remains FastAPI, Uvicorn and Jinja2.

The probe project resolved 69 packages. Its [pyproject](fixtures/mcp-contract/pyproject.toml) and [uv.lock](fixtures/mcp-contract/uv.lock) reproduce the combined core/framework environment. This is a research fixture, not the server package or the core's lockfile. The dependency resolver emitted normalization warnings for upstream historical metadata; resolution and frozen installation both succeeded.

## Reproduce

From the clean repository root, with uv and Python 3.12 available:

```sh
uv sync --project docs/reports/fixtures/mcp-contract --frozen --python 3.12
uv run --project docs/reports/fixtures/mcp-contract --frozen python docs/reports/fixtures/mcp-contract/core_probe.py
uv run --project docs/reports/fixtures/mcp-contract --frozen python docs/reports/fixtures/mcp-contract/probe.py
```

The core probe imports this checkout, creates its own temporary schema-4 database, and removes it. The framework probe sets a temporary `FASTMCP_HOME` before import, uses dummy credentials and ASGI/mock transports, blocks its default external async HTTP transport, and removes the temporary auth state. Both write JSON results beside their script. They never connect to the authoritative Onigiri store or perform real OAuth sign-in.

## Results

The [core probe](fixtures/mcp-contract/core_probe.py) passed 19 checks. [Core JSON](fixtures/mcp-contract/core-result.json) records the six actual signatures, source/function hashes, individual results and expected adapter gaps. Checked mappings:

| Tool | Existing core API |
|---|---|
| search_items | `search.search_text` |
| list_tasks | `query.list_items(kind="task")` |
| get_item | `items.require_item` |
| add_task | `items.create_item(kind="task")` |
| capture_note | `docs.create_note(kind="inbox")` |
| set_status | `items.update_item(expected_revision=...)` |

The core deliberately needs an adapter boundary: it permits non-task status updates, negative/bool query limits, blank titles and arbitrary due text. An existing done status is a no-op, not a fresh evidence assessment. A failed create can require caller rollback/close. The proposed contract handles these facts without changing core domain rules. It preserves exact-key-aware search, revision/claim refusal, structured completion evidence, read-only access and transaction/event attribution.

The [framework probe](fixtures/mcp-contract/probe.py) passed 8 checks. [Framework JSON](fixtures/mcp-contract/probe-result.json) records the actual results: unauthenticated 401 with resource metadata; unexpected Host 421; unexpected Origin 403; exact resource URL; DCR/CIMD/S256 metadata; mocked GitHub numeric subject and required scope; six registered tools; 12 unauthorized call refusals; owner filtering during discovery; three directly rejected disabled writes. Owner tests use real framework auth contexts and dispatch, not a real HTTP OAuth bearer exchange.

The unchanged core baseline passed **1,517 tests, 17 skipped, 93.33% coverage** in 61.42 seconds before this documentation/probe increment. Command:

```sh
PYTHONDONTWRITEBYTECODE=1 COVERAGE_FILE=/private/tmp/onigiri-mcp-baseline.coverage /private/tmp/onigiri-mcp-baseline-env/bin/python -m pytest -p no:cacheprovider --junitxml=/private/tmp/onigiri-mcp-baseline-junit.xml
```

The baseline used the root repository's frozen lockfile, not the newer combined probe resolution. The adapter acceptance suite must run against its own locked environment; these results do not claim the full core suite passed with the probe's dependency upgrades.

## Deployment preflight and remaining evidence

Read-only preflight found Tanner's Mac mini, Tailscale 1.104.5 running, MagicDNS/HTTPS capability, the hostname `tanners-mac-mini.tail1ff778.ts.net`, and no current Funnel route. No `~/.config/onigiri-mcp/env`, dedicated auth-data directory or MCP LaunchAgent existed. Recheck before installation.

Remaining acceptance includes real GitHub owner/non-owner sign-in, Claude registration and tool calls, public Funnel routing/certificates, token/storage persistence across service restart, backup/restore, live-store canary, phone text and the actual intended voice mode. Neither the supplied document's reported local tests nor these probes substitutes for those results.

Review entry point: [remote MCP design](../superpowers/specs/2026-12-10-remote-mcp-design.md). Detailed [tool contract](../specs/2026-12-10-remote-mcp-tools.md) and [authentication contract](../specs/2026-12-10-remote-mcp-auth.md).

Independent contract review found two implementation requirements, now incorporated: existing-only writable SQLite opening after deletion/rename, and interception of value-reflecting framework validation before client output. These are specified acceptance tests, not newly implemented behavior.
