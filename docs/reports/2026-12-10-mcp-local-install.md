# MCP local installation — 2026-12-10

The MCP package and `com.onigiri.mcp` service are installed and running on Tanner’s Mac mini, with all six tools enabled against the restored acceptance copy only. Real GitHub/Claude OAuth, all six tool calls, core write refusals, the real-token owner check, service reload with the existing grant, and public cutoff/recovery have passed. Tailscale Funnel exposes only the authenticated MCP endpoint. No live-store cutover or real-store remote writes have occurred.

## Source and installed runtime

- Branch: `codex/mcp-contract`, clean `onigiri-cli` worktree under `~/.codex/worktrees/mcp-contract/onigiri-cli`.
- Runtime source: `ef7b047` (adapter `f175c87`, privacy fix `efc2bb5`). Operations: `f7a4734`, launcher `d8c793c`.
- Dedicated noneditable installation: `~/.local/share/onigiri-mcp/runtime`. Both installed packages load from its site-packages, not the worktree.
- Verified all 102 tracked installed core/MCP package files against commit `ef7b0476c84f7ec557be04c0c8b178d39bb02bf1`. Payload SHA-256: `cc9b3a2b2767cd92a9f99419ce3a401028d73409e9d2a565097c62501c676dd9`; per-file hashes are saved privately in `~/.local/share/onigiri-mcp/installed-payload.json`.
- Python 3.12.13; onigiri-cli/onigiri-mcp 0.1.0; FastMCP 4.2.8; MCP 2.3.0. The package lock pins the full resolution.
- Package suite: 111 passed in 10.08 seconds after signed-token checks in `6de7942` and fresh-process verification in `bab4a7a`. Independent adapter and runtime reviews found no remaining blockers after the note-slug logging and log-rotation fixes.

## Verified host operations

The loaded and running service plist is `~/Library/LaunchAgents/com.onigiri.mcp.plist`. It runs the installed launcher at `~/.local/share/onigiri-mcp/bin/run-service.sh`, with the protected env file and rotating outcome log. The actual `com.onigiri.mcp` service now has `--allow-writes` enabled and uses `~/.local/share/onigiri-mcp/acceptance`; MCP has not been pointed at the live store. An earlier isolated preflight LaunchAgent used dummy credentials and the restored store copy; it was removed after testing.

Observed preflight results: unauthenticated HTTP 401 with matching OAuth resource metadata; unexpected Host 421; unexpected Origin 403; occupied-port refusal with exit 0; SIGKILL recovery to a new PID; bootout removes the listener; invalid configuration exits once with status 0 and does not restart over the 12-second observation. The source wrapper and installed wrapper match. These preflight checks alone did not prove real OAuth issuance or token persistence; subsequent real-grant acceptance is recorded below.

The Mac’s current idle-sleep setting is one minute. The wrapper runs `caffeinate -is` while the service is alive. Manual sleep, logout, power loss, shutdown and network outages still interrupt service. Reboot/logout and physical-network recovery were not exercised.

`com.onigiri.mcp.backup` is loaded and scheduled for 03:15 local time, retaining 14 daily snapshots. Its first manually triggered job exited 0. Restoring that snapshot into a fresh private directory passed schema-4 diagnosis, retrieval of ONI-188, and a second core-verified backup: 1,614 keys, 1,108 links, 364 evidence records and 12,709 events. The rehearsal directory was removed. A naturally scheduled run has not yet occurred. The earlier `before-mcp-2026-12-10.db` snapshot is preserved.

## Authentication and real connector acceptance

The registered [GitHub OAuth app](https://github.com/settings/applications/4102613) has the exact callback `https://tanners-mac-mini.tail1ff778.ts.net/auth/callback`. Its owner is configured by numeric GitHub identity. The protected environment file and directories are mode 0600/0700. A stable signing key is saved privately. Do not include secrets in chat, logs or Git.

The client secret was entered through the protected local helper, and service configuration was verified without exposing credential values. The running service points to `~/.local/share/onigiri-mcp/acceptance`; the authoritative store remains `~/.local/share/onigiri/onigiri.db`. The actual GitHub Authorized OAuth Apps UI confirms that Onigiri MCP has permission to read all user profile data only.

The real Claude web connector used the published client metadata URL `https://claude.ai/oauth/mcp-oauth-client-metadata`, callback `https://claude.ai/api/mcp/auth_callback` and scope `read:user`. The user completed consent. The [read chat](https://claude.ai/chat/7b13b975-574e-4be0-b62f-9da295958dcf) successfully called `search_items`, `get_item` and `list_tasks`; it also read successfully after service reload with the persisted real grant. After writes were enabled on the copy, global tool refresh exposed six tools, but the existing chat retained three; a [fresh chat](https://claude.ai/chat/ecc29a19-953a-46d3-a42d-a8f2d277ae24) loaded all six. Each write tool was set to **Always ask**, with **Allow once** selected separately for each attempted write. The current UI states that **Needs approval** may auto-run in **Auto** mode.

Independent installed-CLI readback confirmed task `ONI-229` under `ONI-215`, title `MCP acceptance canary 01a25cce-20261210`, and its `backlog` → `working` transition at revision `1` → `2`. Its creation, status and revision events (12635, 12637, 12638) all record `agent:claude-connector`. The inbox note `mcp-acceptance-note-01a25cce-20261210` matched its requested title and body; the CLI exposes no note-event attribution. Real Claude requests then returned `revision_conflict` for stale revision 1, `completion_refused` for done without test evidence, and `item_claimed` while a temporary CLI claim was active. Reads after each refusal showed no unintended state change. The owning CLI session released that claim; the canary is now working, unclaimed, at revision 4.

A controlled owner mismatch retained the real grant, signing key and auth state while temporarily configuring another numeric owner ID on the acceptance service. All six actual tool calls returned `tool_unavailable`, refreshed discovery exposed zero tools, and the denied marker was absent from CLI search. Restoring the configured owner and restarting recovered a read of ONI-229 with the same grant. Tool refresh restored all six tools and preserved the three **Always ask** settings. This proves a real-token configured-owner mismatch; it is not a second-account consent test.

Tailscale 1.104.5 is installed, with hostname `tanners-mac-mini.tail1ff778.ts.net`. Funnel is enabled, and its confirmed sole public route is HTTPS `443 -> 127.0.0.1:8767`. There are no Funnel routes to the local web/calendar ports 8766/8765. The public endpoint is `https://tanners-mac-mini.tail1ff778.ts.net/mcp`.

Automated issued-token checks cover actual proxy issuance and HTTP validation, tampering, expiry, audience, persisted provider reconstruction, two successive fresh server processes using the same issued fixture grant, changed signing keys and mocked upstream revocation. The upstream fixture uses a non-expiring token response. Real issued-grant access and reload persistence have now been observed, but the actual grant's refresh/expiry lifecycle and exact upstream expiry response have not. Dynamic registration has seven-day inactive retention, but no custom request/storage quota.

Actual GitHub grant revocation and reconnect have not occurred. Automatic approval review rejected the final revoke action for lack of specific authorization; the user has been asked, and the grant remains intact. Phone/cellular text and voice, exact grant refresh/expiry behavior, host reboot/logout and physical-network recovery, final human review and live-store cutover remain pending. The successful acceptance-copy checks do not establish those results.

## Claude Duet acceptance

On 2026-12-10, the existing Onigiri connector appeared as **Connected · Custom** in Claude Duet at `https://claude.ai/duet`, with the same MCP endpoint. No duplicate connector, new GitHub grant or server change was required. Duet required routine Claude reauthentication before delivering the first prompt; it delivered that prompt automatically afterward.

Duet reported the exact acceptance canary title `MCP acceptance canary 01a25cce-20261210`, status `working` and revision `4` from `get_item`. Its conversation surface did not expose the raw read response. For a separate `capture_note` request, the UI displayed the exact title/body and **Allow once**/**Decline** controls. After **Allow once**, Duet reported success. Independent installed-CLI `oni note show` confirmed inbox note `mcp-duet-check-01a25cce-20261210`, title `MCP Duet check 01a25cce-20261210`, body `Disposable acceptance-copy note created from Claude Duet text mode.`, created at `2026-12-10T23:04:42` UTC (16:04:42 America/Denver). The CLI does not expose note-event attribution.

This establishes actual Duet text-mode note capture and an individual write approval on the acceptance copy. Recorded audio, continuous voice, phone/cellular, other Duet write-tool approvals and live-store cutover were not tested here.

## Ambiguous-write recovery

A separate installed-runtime local ASGI probe passed three cases: offline before dispatch created zero notes; a real 250 ms MCP client deadline after the server had completed the write produced a timeout; and discarding the completed response produced a transport error. In both post-commit cases, a fresh MCP connection and independent installed-CLI readback found exactly one note. Each case sent one create request and made zero create retries. This supports searching before retrying an uncertain write. The probe used a static fixture identity and private disposable stores; it does not claim real GitHub, Claude, phone or physical-network response-loss testing. Reproducible script and results: `/private/tmp/mcp-ambiguous-write-gr0oy6jk/probe.py` and `run-du45mz5u/result.json` in that directory.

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

All ten initial GET requests completed without an OAuth grant, registration or MCP tool call. These were transport and discovery results; the later real OAuth/tool evidence is recorded above. The external web tool could not fetch the endpoint in two bounded attempts and supplied no HTTP/DNS reason. The direct probe ran from this Mac through the public IPs. Subsequent actual Claude connector calls establish remote-client reachability; phone/cellular verification remains open. IPv6 DNS records were returned, but IPv6 connections were not tested.

The exact public route was then disabled with `tailscale funnel --bg --https=443 off`: Funnel status became `{}`, the local service still returned 401, and a fresh actual Claude read failed with `Error POSTing to endpoint: Bad Gateway`. Restoring the same sole HTTPS `443 -> 127.0.0.1:8767` mapping recovered a read of ONI-229 (working, revision 4) through the existing connection. This verifies public cutoff and recovery without revoking the grant.

## Environment-limited core regression

The original frozen-core baseline passed 1,517 tests with 17 skipped and 93.33% coverage. Combined-dependency full runs encountered filesystem failures on the nearly full APFS volume. Bounded runs captured `SQLITE_IOERR_SHMSIZE` at approximately 140–167 MiB free. Every non-skipped collected core case has passing evidence across segmented runs and isolated retries; no uninterrupted combined-environment green run is claimed. No persistent dependency regression was reproduced.

Pruning unreachable uv cache entries removed 769.3 MiB logically, but the drive still had under 0.6 GiB free afterward. More disk headroom is needed for reliable operation and future backups. Unrelated files were left intact.

See the [operator runbook](../guides/onigiri-mcp.md). Detailed local evidence is retained in `/private/tmp/onigiri-mcp-service-preflight.json`, `/private/tmp/onigiri-mcp-backup-installed.json`, `/private/tmp/mcp-runtime-report.md`, `/private/tmp/mcp-regression-report.md`, `/private/tmp/mcp-public-transport-report.md`, `/private/tmp/mcp-public-transport-result.json`, `/private/tmp/mcp-real-connector-browser-evidence.md` and `/private/tmp/mcp-real-connector-cli-evidence.md`. The latest cutoff/recovery and revocation-status observations are also recorded in the supervising chat.
