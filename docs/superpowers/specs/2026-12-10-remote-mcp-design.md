# Remote Onigiri MCP server

Status: approved by Tanner on 2026-12-10 (ONI-193), prepared under ONI-188. Approval covers this implementation contract; deployment acceptance is recorded separately below. The implementation target is the clean `onigiri-cli` repository, base `6a9c27c0188745b6bc9421f2137ba925cbfecf8c`; the archived `onigiri` repository is historical reference material.

## Outcome

Claude can search Onigiri, inspect tasks, add a task under an existing story, capture an inbox note and change a task's status through an authenticated connector. The authoritative SQLite database stays on Tanner's Mac mini. Claude processes the returned/captured text through its service; local storage does not imply local-only processing.

The delivery goal includes the package, a verified local service, Funnel, the Claude connector, and an operator runbook. Real sign-in/consent and a phone check may require Tanner's interaction. A local probe is not evidence that the public connector or voice mode works.

## Recommended design and alternatives

Use FastMCP 4.2.8's GitHub OAuth provider and Tailscale Funnel. This follows the supplied December setup document while correcting the input-validation, authorization, Host/Origin and retry gaps found during review. It uses the existing public `ts.net` hostname and no extra cloud data store.

The official MCP SDK with a separate authorization service would add another identity-service integration. Cloudflare Tunnel is a reasonable later transport replacement for an owned domain but has the same Mac uptime limits. A cloud capture queue would introduce new storage and retry semantics; it is outside this release. The August local-only design remains a useful boundary reference, but its full tool/resource surface is not part of this six-tool remote release.

## Package boundary

Create `packages/onigiri-mcp/` as an independently installable distribution within the clean repository. Its import package is `onigiri_mcp`, and its entry point is `oni-mcp`. Core keeps its current three runtime dependencies and receives no MCP SDK dependency, migration or new domain logic.

The package pins `fastmcp==4.2.8` and uses the tested local `onigiri-cli==0.1.0` source. A package-local `uv.lock` records the full tested resolution, including MCP SDK 2.3.0. Python 3.12 is the initial deployment runtime; the clean core requires >=3.12. Use a local path source to the repository root for development. The installed service uses a non-editable build from the verified source, with its commit and artifact identity recorded; the shared version number alone does not establish source parity.

Keep modules small and concrete:

- `settings.py`: strict environment/CLI configuration, existing-store selection, no secret display.
- `schemas.py`: typed tool inputs, bounds and bounded output projections.
- `errors.py`: fixed safe error codes/messages.
- `auth.py`: GitHub provider construction and the single numeric-owner predicate.
- `server.py`: factory, six registrations, per-request connection lifecycle and entry point.

Tests live under the separate package and use disposable stores. Core's existing suite continues to run independently. No generic storage layer, plugin registry, subprocess wrapper or dynamic tool loading is needed.

## Public tool contract

The [six-tool contract](../../../docs/specs/2026-12-10-remote-mcp-tools.md) specifies exact inputs, outputs, limits and errors. The three reads are `search_items`, `list_tasks`, and `get_item`. Writes are `add_task`, `capture_note`, and task-only `set_status`.

The defaults and boundaries are deliberate:

- Search returns at most 25 hits; task lists at most 50 rows. Limits are strict positive integers, so booleans, numeric strings, negative values and over-cap values fail validation.
- Titles are nonblank and at most 240 characters; capture bodies are at most 8,192 characters; search text is at most 1,000. Due dates are valid `YYYY-MM-DD` calendar dates.
- Item bodies are previews of at most 8,192 characters with explicit truncation and original character counts. Read responses have a 128 KiB JSON-byte ceiling. IDs/revisions are never truncated.
- `set_status` accepts only task keys and requires a current revision. It cannot create evidence, force completion, claim/reclaim work, or bypass a retained claim. Existing structured evidence and blocker checks remain authoritative.
- Every successful mutation uses the fixed actor `agent:claude-connector`; actor is not a tool parameter.
- No raw SQL, shell/test execution, delete, force, claim-management or memory-approval tool exists. No title or stored body is interpreted as an instruction.

Tool inputs reject unknown properties. Tool-level errors use `isError=true` with bounded JSON `{code,message}`; schema and domain errors do not echo sensitive input. Intercept framework validation errors before they reach the client; native FastMCP validation may reflect values despite mask_error_details. Sanitize handler exceptions before framework traceback logging. The final package tests must exercise validation through the actual MCP protocol, not only Pydantic in isolation.

## Store lifecycle and write semantics

Resolve the explicit service `ONIGIRI_HOME` to the existing intended database. Do not initialize a missing path or call `db.init_schema` in the service. Startup and every request validate the schema (4 for this verified base), so a later incompatible migration by another client stops affected operations.

Open, use and close one SQLite connection within each synchronous tool call; FastMCP executes it in a worker. Reads use read-only connections. Writes use an existing-only SQLite URI (mode=rw), the core-equivalent connection pragmas and a schema check before WAL configuration; this also prevents accidental creation if the file disappears after startup. Writes preserve existing core transactions. On failure, rollback and close before mapping the error, including create helpers that may leave an uncommitted transaction. Do not share connections across calls.

A create can fail due to a concurrent key/slug collision; classify it as a conflict, not necessarily invalid user input. A transport error can follow a successful commit. There is no automatic create replay, exactly-once promise or offline queue. Search/read the current state before deciding to retry. A status no-op returns stored state and does not assert that completion evidence was checked again.

## Authentication and HTTP

The [authentication contract](../../../docs/specs/2026-12-10-remote-mcp-auth.md) defines provider options, token/storage behavior and acceptance checks.

Use a GitHub OAuth App requesting only `read:user`. Compare the verified numeric subject to Tanner's configured numeric GitHub ID. Apply the owner predicate to all tool registrations so both tool discovery and execution are owner-filtered. Never authorize with an MCP client name, metadata, header, username or session ID.

The selected local address is `127.0.0.1:8767`; the MCP path is `/mcp`. Enable `host_origin_protection=True` explicitly and allow the public hostname. FastMCP's allowlist alone does not enable the guard. Keep access logging disabled because OAuth callback URLs contain codes. Unexpected Host and nonempty Origin must fail with the tested guard behavior. Do not expose web/calendar ports 8766/8765.

Startup is read-only by default. The three writes are omitted/disabled from discovery and direct invocation until `--allow-writes` is deliberately configured. There is no tool to enable writes. All six tools are enabled on the disposable acceptance store for testing before live rollout. Claude's three write-tool permission settings initially require user approval.

## Configuration and service

Use `~/.config/onigiri-mcp/env` (0600) under a 0700 directory. Required values:

| Name | Purpose |
|---|---|
| `ONIGIRI_MCP_PUBLIC_HOST` | Lowercase public HTTPS hostname, no scheme/port/path |
| `ONIGIRI_MCP_OWNER_ID` | Numeric owner ID, serialized as a string |
| `ONIGIRI_MCP_GITHUB_CLIENT_ID` | GitHub OAuth application client ID |
| `ONIGIRI_MCP_GITHUB_CLIENT_SECRET` | Application secret |
| `ONIGIRI_MCP_JWT_SIGNING_KEY` | Stable random 32-byte key encoded as 64 hexadecimal characters |
| `ONIGIRI_HOME` | Explicit store directory; test copy before live cutover |
| `FASTMCP_HOME` | Explicit persistent auth-state directory |

The launcher requires `--env-file` and loads literal `KEY=value` entries before importing FastMCP; shell syntax, quotes, duplicates, and unknown keys are rejected. Both home paths must be absolute. Use a dedicated auth home at `~/.local/share/onigiri-mcp/fastmcp`, protected for the service user. Default provider storage encrypts OAuth state and is keyed by the signing material. Preserve both key and storage path across restarts. Dynamic client registrations expire after seven inactive days; successful token exchanges refresh retention. This is not a request-rate or disk-usage quota. Never commit, print, or collect the secrets in chat.

Use a LaunchAgent with explicit executable and working directory, `RunAtLoad`/`KeepAlive`, and sanitized bounded logs. It runs only while Tanner is logged in. Record sleep/power settings and observed limitations. A private launcher/service is independent of whether the Onigiri native window is open.

The current host preflight observed Tanner's Mac mini, Tailscale 1.104.5 running, MagicDNS/HTTPS available, hostname `tanners-mac-mini.tail1ff778.ts.net`, and no existing Funnel routes. Recheck before mutation. The proposed GitHub callback is `https://tanners-mac-mini.tail1ff778.ts.net/auth/callback`; connector URL is `https://tanners-mac-mini.tail1ff778.ts.net/mcp`.

Tanner may need to complete GitHub application setup/account consent and connect Claude in the browser. Prepare and test everything possible first. Funnel publication is only appropriate once the authenticated local endpoint refuses unauthorized requests. If an existing route appears, preserve it and resolve the conflict rather than resetting unrelated configuration.

## Ordered acceptance and rollout

1. **Contract (ONI-188):** Record dependency resolution, direct core API probes, HTTP/provider probes and the clean-core baseline. Review this spec and the two detailed contracts. Source inspection, mocked upstream identity and local protocol results are labeled separately from real OAuth.
2. **Tools (ONI-194):** Test the six public schemas, bounded/strict validation, read projections, event attribution, stale revisions/claims, completion/blocker rules, failure rollback, database contention and unknown write outcomes on a disposable store.
3. **Auth (ONI-201):** Test unauthenticated/invalid token, owner/non-owner discovery and calls, metadata, redirect/PKCE restrictions, Host/Origin checks, read-only direct-call refusal, persistent state/restart and redaction.
4. **Mac service (ONI-208):** Install a non-editable tested package against a restored copy, configure protected secrets/auth storage, verify launchd restart and log policy, and validate a daily backup plus restoration to a different store.
5. **Connector (ONI-215):** Publish only port 8767, verify external discovery and actual GitHub/Claude sign-in, exercise web and phone text workflows, and separately record the intended voice-mode result. A mocked identity check cannot substitute for real sign-in acceptance.
6. **Live rollout (ONI-221):** Validate a fresh live backup, confirm the authoritative path with reads, enable the three approved writes, run a clearly identified canary and inspect CLI/app events. Verify service recovery and precise access cutoff, then deliver the runbook. Keep canary history; no deletion or forced completion is needed.

The CLI/app test baseline already passed on the unchanged worktree: 1,517 passed, 17 skipped, 93.33% coverage. Runtime-probe details and the dependency lock are recorded in the [compatibility report](../../reports/2026-12-10-mcp-compatibility.md). End-to-end OAuth, Funnel and mobile/voice remain deployment acceptance work until actually exercised.

## Sources and scope

The user-supplied December 9 setup document is retained as Onigiri note `onigiri-mcp-setup-source-and-planning-notes-2026-12-09`. The [August draft](../../../docs/specs/2026-08-08-onigiri-mcp.md) is historical context. The detailed contracts link pinned framework source and current provider/client documentation. No historical claim is promoted to passing test evidence.

Tanner authorized the ONI-188 active-story exception and asked to work until the MCP server is set up. ONI-193 records his review of this concrete contract. Later acceptance results remain honest and separate; this document does not mark a deployment complete.
