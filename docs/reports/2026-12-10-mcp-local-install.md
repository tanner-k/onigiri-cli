# MCP local installation — 2026-12-10

The MCP package and local service are installed on Tanner’s Mac mini. Public access and real GitHub/Claude authentication are not active yet: the GitHub OAuth app exists, but its client secret must still be generated and entered through the protected local helper. No real-store remote writes have been enabled.

## Source and installed runtime

- Branch: `codex/mcp-contract`, clean `onigiri-cli` worktree under `~/.codex/worktrees/mcp-contract/onigiri-cli`.
- Runtime source: `ef7b047` (adapter `f175c87`, privacy fix `efc2bb5`). Operations: `f7a4734`, launcher `d8c793c`.
- Dedicated noneditable installation: `~/.local/share/onigiri-mcp/runtime`. Both installed packages load from its site-packages, not the worktree.
- Verified all 102 tracked installed core/MCP package files against commit `ef7b0476c84f7ec557be04c0c8b178d39bb02bf1`. Payload SHA-256: `cc9b3a2b2767cd92a9f99419ce3a401028d73409e9d2a565097c62501c676dd9`; per-file hashes are saved privately in `~/.local/share/onigiri-mcp/installed-payload.json`.
- Python 3.12.13; onigiri-cli/onigiri-mcp 0.1.0; FastMCP 4.2.8; MCP 2.3.0. The package lock pins the full resolution.
- Package suite: 111 passed in 10.08 seconds after signed-token checks in `6de7942` and fresh-process verification in `bab4a7a`. Independent adapter and runtime reviews found no remaining blockers after the note-slug logging and log-rotation fixes.

## Verified host operations

The prepared service plist is `~/Library/LaunchAgents/com.onigiri.mcp.plist`. It runs the installed launcher at `~/.local/share/onigiri-mcp/bin/run-service.sh`, with the protected env file and rotating outcome log. The real service is unloaded pending credentials. An isolated preflight LaunchAgent used dummy credentials and the restored store copy; it was removed after testing.

Observed preflight results: unauthenticated HTTP 401 with matching OAuth resource metadata; unexpected Host 421; unexpected Origin 403; occupied-port refusal with exit 0; SIGKILL recovery to a new PID; bootout removes the listener; invalid configuration exits once with status 0 and does not restart over the 12-second observation. The source wrapper and installed wrapper match. These checks do not prove real OAuth issuance or token persistence.

The Mac’s current idle-sleep setting is one minute. The wrapper runs `caffeinate -is` while the service is alive. Manual sleep, logout, power loss, shutdown and network outages still interrupt service. Reboot/logout and physical-network recovery were not exercised.

`com.onigiri.mcp.backup` is loaded and scheduled for 03:15 local time, retaining 14 daily snapshots. Its first manually triggered job exited 0. Restoring that snapshot into a fresh private directory passed schema-4 diagnosis, retrieval of ONI-188, and a second core-verified backup: 1,614 keys, 1,108 links, 364 evidence records and 12,709 events. The rehearsal directory was removed. A naturally scheduled run has not yet occurred. The earlier `before-mcp-2026-12-10.db` snapshot is preserved.

## Authentication and remaining acceptance

The registered [GitHub OAuth app](https://github.com/settings/applications/4102613) has the exact callback `https://tanners-mac-mini.tail1ff778.ts.net/auth/callback`. Its owner is configured by numeric GitHub identity. The protected environment file and directories are mode 0600/0700. A stable signing key is saved privately. Do not include secrets in chat, logs or Git.

Run `python3 ~/.config/onigiri-mcp/save-secret.py` locally after generating the app’s secret. The helper prompts without echo and updates only the client-secret value atomically. Then validate configuration, start the service and complete real OAuth/Funnel/Claude acceptance against the restored copy. The production store path remains `~/.local/share/onigiri/onigiri.db`; the configured service home currently points to `~/.local/share/onigiri-mcp/acceptance`.

Tailscale 1.104.5 is installed, with hostname `tanners-mac-mini.tail1ff778.ts.net`. A temporary authenticated transport probe reached local readiness, but `tailscale funnel --bg --yes 8767` reported that Funnel is not enabled on this tailnet. The CLI wait was canceled, the temporary service/configuration was removed, and both Funnel and Serve inventories were confirmed empty. Tailnet enablement is an additional account prerequisite before public verification. Web, mobile text and phone voice have not been verified. Automated issued-token checks now cover actual proxy issuance and HTTP validation, tampering, expiry, audience, persisted provider reconstruction, two successive fresh server processes using the same issued grant, changed signing keys and mocked upstream revocation. The upstream fixture uses a non-expiring token response; the actual GitHub OAuth App response remains unobserved. Real account sign-in/restart, public route cutoff, final human review and live write cutover remain open. Dynamic registration has seven-day inactive retention, but no custom request/storage quota.

## Environment-limited core regression

The original frozen-core baseline passed 1,517 tests with 17 skipped and 93.33% coverage. Combined-dependency full runs encountered filesystem failures on the nearly full APFS volume. Bounded runs captured `SQLITE_IOERR_SHMSIZE` at approximately 140–167 MiB free. Every non-skipped collected core case has passing evidence across segmented runs and isolated retries; no uninterrupted combined-environment green run is claimed. No persistent dependency regression was reproduced.

Pruning unreachable uv cache entries removed 769.3 MiB logically, but the drive still had under 0.6 GiB free afterward. More disk headroom is needed for reliable operation and future backups. Unrelated files were left intact.

See the [operator runbook](../guides/onigiri-mcp.md). Detailed local evidence is retained in `/private/tmp/onigiri-mcp-service-preflight.json`, `/private/tmp/onigiri-mcp-backup-installed.json`, `/private/tmp/mcp-runtime-report.md` and `/private/tmp/mcp-regression-report.md`.
