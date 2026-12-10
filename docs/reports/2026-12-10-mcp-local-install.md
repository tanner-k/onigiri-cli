# MCP local installation — 2026-12-10

The MCP package and `com.onigiri.mcp` service are installed and running on Tanner’s Mac mini in read-only mode against the restored acceptance copy. The GitHub client secret has been entered, configuration has been verified, and Tailscale Funnel now exposes the authenticated endpoint publicly. Public TLS, discovery and rejection checks passed; real GitHub/Claude sign-in remains pending. No real-store remote writes have been enabled.

## Source and installed runtime

- Branch: `codex/mcp-contract`, clean `onigiri-cli` worktree under `~/.codex/worktrees/mcp-contract/onigiri-cli`.
- Runtime source: `ef7b047` (adapter `f175c87`, privacy fix `efc2bb5`). Operations: `f7a4734`, launcher `d8c793c`.
- Dedicated noneditable installation: `~/.local/share/onigiri-mcp/runtime`. Both installed packages load from its site-packages, not the worktree.
- Verified all 102 tracked installed core/MCP package files against commit `ef7b0476c84f7ec557be04c0c8b178d39bb02bf1`. Payload SHA-256: `cc9b3a2b2767cd92a9f99419ce3a401028d73409e9d2a565097c62501c676dd9`; per-file hashes are saved privately in `~/.local/share/onigiri-mcp/installed-payload.json`.
- Python 3.12.13; onigiri-cli/onigiri-mcp 0.1.0; FastMCP 4.2.8; MCP 2.3.0. The package lock pins the full resolution.
- Package suite: 111 passed in 10.08 seconds after signed-token checks in `6de7942` and fresh-process verification in `bab4a7a`. Independent adapter and runtime reviews found no remaining blockers after the note-slug logging and log-rotation fixes.

## Verified host operations

The loaded and running service plist is `~/Library/LaunchAgents/com.onigiri.mcp.plist`. It runs the installed launcher at `~/.local/share/onigiri-mcp/bin/run-service.sh`, with the protected env file and rotating outcome log. The actual `com.onigiri.mcp` service is read-only and uses `~/.local/share/onigiri-mcp/acceptance`. An earlier isolated preflight LaunchAgent used dummy credentials and the restored store copy; it was removed after testing.

Observed preflight results: unauthenticated HTTP 401 with matching OAuth resource metadata; unexpected Host 421; unexpected Origin 403; occupied-port refusal with exit 0; SIGKILL recovery to a new PID; bootout removes the listener; invalid configuration exits once with status 0 and does not restart over the 12-second observation. The source wrapper and installed wrapper match. These checks do not prove real OAuth issuance or token persistence.

The Mac’s current idle-sleep setting is one minute. The wrapper runs `caffeinate -is` while the service is alive. Manual sleep, logout, power loss, shutdown and network outages still interrupt service. Reboot/logout and physical-network recovery were not exercised.

`com.onigiri.mcp.backup` is loaded and scheduled for 03:15 local time, retaining 14 daily snapshots. Its first manually triggered job exited 0. Restoring that snapshot into a fresh private directory passed schema-4 diagnosis, retrieval of ONI-188, and a second core-verified backup: 1,614 keys, 1,108 links, 364 evidence records and 12,709 events. The rehearsal directory was removed. A naturally scheduled run has not yet occurred. The earlier `before-mcp-2026-12-10.db` snapshot is preserved.

## Authentication and remaining acceptance

The registered [GitHub OAuth app](https://github.com/settings/applications/4102613) has the exact callback `https://tanners-mac-mini.tail1ff778.ts.net/auth/callback`. Its owner is configured by numeric GitHub identity. The protected environment file and directories are mode 0600/0700. A stable signing key is saved privately. Do not include secrets in chat, logs or Git.

The client secret has now been entered through the protected local helper, and service configuration has been verified without exposing credential values. The running service points to `~/.local/share/onigiri-mcp/acceptance`; the production store remains `~/.local/share/onigiri/onigiri.db`. Real GitHub/Claude OAuth acceptance is the next step against the copy.

Tailscale 1.104.5 is installed, with hostname `tanners-mac-mini.tail1ff778.ts.net`. Funnel is enabled, and its confirmed sole public route is HTTPS `443 -> 127.0.0.1:8767`. There are no Funnel routes to the local web/calendar ports 8766/8765. The public endpoint is `https://tanners-mac-mini.tail1ff778.ts.net/mcp`.

Automated issued-token checks cover actual proxy issuance and HTTP validation, tampering, expiry, audience, persisted provider reconstruction, two successive fresh server processes using the same issued fixture grant, changed signing keys and mocked upstream revocation. The upstream fixture uses a non-expiring token response; the actual GitHub OAuth App response remains unobserved. Dynamic registration has seven-day inactive retention, but no custom request/storage quota.

Real GitHub/Claude sign-in and authorized tool access, independent off-host/cellular access, mobile text and phone voice, actual-grant restart/refresh/revocation behavior, public access cutoff, final human review and live-store cutover remain pending. Public endpoint checks do not complete those acceptance steps.

## Verified public transport

At 20:46:58–20:47:04 UTC on 2026-12-10, a GET-only probe tested the public Funnel addresses directly. The Mac’s resolver returns tailnet address `100.67.117.102`; public Google DNS-over-HTTPS returned IPv4 addresses `208.111.34.11` and `208.111.35.209`. Connecting to each public address with the correct TLS SNI and Host avoided using that private resolver result. Both connections verified TLS 1.3 and a Let’s Encrypt certificate for the exact hostname, valid through 2027-03-10.

Observed HTTP results:

| Check | Result |
|---|---|
| Public `/mcp` without authentication, on both IPv4 addresses | 401 with the exact public protected-resource metadata URL |
| `/.well-known/oauth-protected-resource/mcp` | 200; resource exactly `https://tanners-mac-mini.tail1ff778.ts.net/mcp` |
| `/.well-known/oauth-authorization-server` | 200; correct public issuer/endpoints, `read:user`, S256 and published-client metadata support advertised |
| Invalid bearer token | 401 with `invalid_token` challenge |
| Disallowed Origin | 403, `Forbidden Origin` |
| Allowed public Origin without authentication | 401 |
| Disallowed Host with valid TLS SNI | 421, `Misdirected Request` |
| Forged forwarded host/protocol headers | Authentication still required; challenge and resource metadata retain the configured public HTTPS URLs |

All ten GET requests completed without an OAuth grant, registration or MCP tool call. These are observed transport and discovery results; advertised OAuth capabilities are not evidence of a completed sign-in. The external web tool could not fetch the endpoint in two bounded attempts and supplied no HTTP/DNS reason. The successful probe ran from this Mac through the public IPs, so independent off-host/cellular verification remains open. IPv6 DNS records were returned, but IPv6 connections were not tested.

## Environment-limited core regression

The original frozen-core baseline passed 1,517 tests with 17 skipped and 93.33% coverage. Combined-dependency full runs encountered filesystem failures on the nearly full APFS volume. Bounded runs captured `SQLITE_IOERR_SHMSIZE` at approximately 140–167 MiB free. Every non-skipped collected core case has passing evidence across segmented runs and isolated retries; no uninterrupted combined-environment green run is claimed. No persistent dependency regression was reproduced.

Pruning unreachable uv cache entries removed 769.3 MiB logically, but the drive still had under 0.6 GiB free afterward. More disk headroom is needed for reliable operation and future backups. Unrelated files were left intact.

See the [operator runbook](../guides/onigiri-mcp.md). Detailed local evidence is retained in `/private/tmp/onigiri-mcp-service-preflight.json`, `/private/tmp/onigiri-mcp-backup-installed.json`, `/private/tmp/mcp-runtime-report.md`, `/private/tmp/mcp-regression-report.md`, `/private/tmp/mcp-public-transport-report.md` and `/private/tmp/mcp-public-transport-result.json`.
