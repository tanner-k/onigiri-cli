# Onigiri MCP runtime

The `oni-mcp` entry point serves the existing Onigiri store at `127.0.0.1:8767/mcp`.
It requires a protected environment file and starts with only the three read tools enabled.

```sh
oni-mcp --env-file /absolute/private/env --check-config
oni-mcp --env-file /absolute/private/env --log-file /absolute/private/service.log
```

Add `--allow-writes` only for the reviewed deployment or a disposable acceptance store.
**With writes on, set every write tool to "Always ask" in Claude and never use Auto mode.**
Item text is stored data that anyone with write access may have written. A note can
contain instructions that steer Claude into changing your tasks, and your approval of
each write is the only barrier.
The service never initializes a missing database. `--check-config` validates the store
and configuration without importing FastMCP, contacting GitHub, or opening a listener.

The environment file must be an absolute path to a current-user regular file with
mode `0600`, inside a current-user directory with mode `0700`. Use exactly these seven
keys, one literal `KEY=value` per line. Blank lines and full-line `#` comments are allowed.
Quotes, shell expansion, `export`, duplicate/unknown keys, and empty values are rejected.
Values come from the file, not similarly named ambient environment variables.

| Key | Value |
| --- | --- |
| `ONIGIRI_MCP_GITHUB_CLIENT_ID` | GitHub OAuth App client ID |
| `ONIGIRI_MCP_GITHUB_CLIENT_SECRET` | GitHub OAuth App client secret |
| `ONIGIRI_MCP_OWNER_ID` | Positive numeric GitHub user ID |
| `ONIGIRI_MCP_PUBLIC_HOST` | Lowercase public DNS hostname, without scheme, port, or path |
| `ONIGIRI_MCP_JWT_SIGNING_KEY` | Stable random 32-byte key encoded as 64 hexadecimal characters |
| `ONIGIRI_HOME` | Absolute directory containing the existing `onigiri.db` |
| `FASTMCP_HOME` | Absolute dedicated auth-state directory, separate from the store |

Store credentials securely; never paste them into logs, source control, or chat.
The runtime creates a missing auth directory with mode `0700` and refuses an existing
directory with weaker permissions or a symlink. It sets `FASTMCP_HOME` before importing
FastMCP and keeps debug/framework/access logging disabled. OAuth state persists under
`FASTMCP_HOME/oauth-proxy/`; preserve both the directory and signing key across restarts.
Rotating the signing key requires reconnecting clients.

Register the GitHub OAuth App callback as `https://<public-host>/auth/callback`.
The provider requests only `read:user`, requires consent, supports CIMD, and permits
only Claude's hosted callback `https://claude.ai/api/mcp/auth_callback`.
Dynamic OAuth client registrations expire after seven inactive days; successful token
exchanges refresh retention. Reconnect if an inactive client's registration expires.
Dynamic client registration is refused (`/register` returns 403); Claude connects with
its published client metadata document. Sign-in starts (`/authorize`) are limited to 10
per minute across all callers and pause while less than 1 GiB of disk is free. Only the
configured owner can exchange a code for a token. Still monitor host disk space.
All tools check the verified numeric owner. Host/Origin validation is enabled explicitly;
only loopback is bound, and forwarded headers are trusted only from `127.0.0.1`.

Optional outcome logs use a private `0600` file in a `0700` directory and rotate at
1 MiB with three backups. They contain only sanitized adapter outcome events.
Raw framework/provider messages, callback query strings, and access logs are suppressed.
OAuth callback failures return fixed messages. Without `--log-file`, outcome logging
is discarded; startup failures use fixed stderr diagnostics.

The offline runtime tests cover config permissions and rejection, redaction, actual
ASGI metadata/Host/Origin/redirect/PKCE behavior, mocked GitHub identity/revocation,
registration persistence, key rotation, and logging. Actual GitHub/Claude OAuth,
Funnel, launchd recovery, and phone/voice acceptance remain deployment checks.
