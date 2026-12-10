# Onigiri MCP on Tanner’s Mac mini

The Mac serves MCP on `127.0.0.1:8767/mcp`. The public connector URL, once Funnel is enabled, is `https://tanners-mac-mini.tail1ff778.ts.net/mcp`. Onigiri’s authoritative SQLite store is `/Users/tannerkunz/.local/share/onigiri/onigiri.db`. Use the isolated acceptance copy for the first service and connector checks.

## Install and configure

Run these commands as Tanner from the reviewed checkout. Record the source commit and runtime versions before replacing a deployment.

```sh
service="$HOME/.local/share/onigiri-mcp"
install -d -m 700 "$service" "$service/bin" "$service/logs" "$service/backups" "$HOME/.config/onigiri-mcp"
UV_PROJECT_ENVIRONMENT="$service/runtime" uv sync --project packages/onigiri-mcp \
  --locked --python 3.12 --no-dev --no-editable
install -m 600 packages/onigiri-mcp/scripts/backup.py "$service/backup.py"
install -m 700 packages/onigiri-mcp/scripts/run-service.sh "$service/bin/run-service.sh"
"$service/runtime/bin/python" --version
"$service/runtime/bin/python" -c 'from importlib.metadata import version; print({p: version(p) for p in ("onigiri-cli", "onigiri-mcp", "fastmcp", "mcp")})'
git rev-parse HEAD
```

Use the seven literal settings in the [runtime README](../../packages/onigiri-mcp/README.md). Keep the env file at `/Users/tannerkunz/.config/onigiri-mcp/env` with mode `0600` in its `0700` directory. Set `ONIGIRI_MCP_PUBLIC_HOST` to `tanners-mac-mini.tail1ff778.ts.net`. Set `ONIGIRI_HOME` to the absolute path of the restored copy under `$service/acceptance` and `FASTMCP_HOME` to `/Users/tannerkunz/.local/share/onigiri-mcp/fastmcp`. Configure the GitHub OAuth App callback as `https://tanners-mac-mini.tail1ff778.ts.net/auth/callback`. Enter credentials in a protected local editor. Preserve the private `FASTMCP_HOME` and the stable signing key together across upgrades and restarts. Changing the key requires reconnecting Claude.

```sh
"$service/runtime/bin/oni-mcp" --env-file "$HOME/.config/onigiri-mcp/env" \
  --log-file "$service/logs/server.log" --check-config
```

## LaunchAgent and local verification

The service LaunchAgent is `~/Library/LaunchAgents/com.onigiri.mcp.plist` in `gui/501`. Set `ProgramArguments` to the absolute paths for `$service/bin/run-service.sh`, the runtime directory, the env file and `server.log`, in that order. Set `WorkingDirectory` to the service directory. Set `RunAtLoad` and restart on an unsuccessful exit. The wrapper checks configuration and calls `/usr/bin/caffeinate -is` with the installed `oni-mcp` executable and protected env and log paths. The default arguments omit `--allow-writes`. Outcome logs rotate in `$service/logs` with restricted permissions.

Bootstrap the plist if it is unloaded. Restart an already loaded service with `kickstart -k`.

```sh
launchctl bootstrap gui/501 "$HOME/Library/LaunchAgents/com.onigiri.mcp.plist"
launchctl kickstart -k gui/501/com.onigiri.mcp
curl -sS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8767/mcp
```

An unauthenticated request to the running service should return `401`. The LaunchAgent discards stdout and stderr. If the service fails to start, check the state and last exit status with `launchctl print gui/501/com.onigiri.mcp`, then run the protected `--check-config` command above. If needed, stop the LaunchAgent and run `$service/bin/run-service.sh` in the foreground with the same runtime, env and log paths to see fixed startup diagnostics. Stop the foreground process before bootstrapping the LaunchAgent again. If the wrapper exited normally after rejecting configuration, kickstart the loaded service after repairing it.

Local preflight with the installed runtime, an isolated copy and dummy credentials verified startup, crash recovery, stop and Host/Origin checks. GitHub OAuth and the Claude connector require the publication checks below.

This per-user service runs while Tanner is logged in. Caffeinate holds idle and AC system-sleep assertions while the server process runs. Manual sleep, logout, shutdown, power loss and network loss can interrupt access. After reboot, sign back in and check the local listener. Funnel can persist independently of the listener.

## Backups and restore rehearsal

`com.onigiri.mcp.backup` runs daily at 03:15 local time in `gui/501`. Its plist uses `StartCalendarInterval` with hour 3 and minute 15. Set its `ProgramArguments` to the absolute executable and arguments below. It always uses the authoritative store, including while MCP points at the acceptance copy.

```sh
"$service/runtime/bin/python" "$service/backup.py" \
  --oni "$service/runtime/bin/oni" \
  --source-home "$HOME/.local/share/onigiri" \
  --destination "$service/backups" --keep 14
```

Bootstrap `~/Library/LaunchAgents/com.onigiri.mcp.backup.plist` in `gui/501` if it is unloaded. Use the same command for a manual backup. Check the newest timestamped backup and the job exit status after the first scheduled run and after an extended logout or outage. The script stages a snapshot with `oni backup` and publishes it after SQLite integrity and core snapshot checks pass. It keeps 14 timestamped daily backups and preserves manual backups such as `before-mcp-2026-12-10.db`. Keep enough disk space for the next complete snapshot before retention.

To rehearse a restore, set `snapshot` to a verified backup file. Copy that closed snapshot into a fresh private directory, then diagnose and verify the restored database there.

```sh
restore="$(mktemp -d "$service/restore.XXXXXXXX")" &&
  install -m 600 "$snapshot" "$restore/onigiri.db" &&
  ONIGIRI_HOME="$restore" "$service/runtime/bin/oni" doctor --json &&
  ONIGIRI_HOME="$restore" "$service/runtime/bin/oni" backup "$restore/verified.db" --json
```

Review the restore’s reported schema and row counts. Set the service env to the restored directory only for a deliberate recovery or acceptance test, with writes disabled. Keep the authoritative file and its sidecars in place while proving the isolated restore.

## OAuth state backup and recovery

The daily SQLite snapshots do not contain OAuth registrations, grants or signing material. Before an upgrade or credential change, stop the MCP LaunchAgent and make a separate matched copy of its protected env file and `FASTMCP_HOME`. Stop the job with `launchctl bootout gui/501/com.onigiri.mcp` when it is loaded; confirm the listener has stopped before copying state.

```sh
(
  set -e
  service="$HOME/.local/share/onigiri-mcp"
  umask 077
  install -d -m 700 "$service/auth-backups"
  auth_snapshot="$(mktemp -d "$service/auth-backups/auth.XXXXXXXX")"
  install -m 600 "$HOME/.config/onigiri-mcp/env" "$auth_snapshot/env"
  ditto "$service/fastmcp" "$auth_snapshot/fastmcp"
  install -m 600 "$service/release.json" "$auth_snapshot/release.json"
  printf '%s\n' "Completed paired OAuth snapshot: $auth_snapshot"
)
```

If any copy fails, the block stops and the new directory is incomplete; do not use it for recovery. Only the final completion message indicates that every copy succeeded. These snapshots contain credentials. Keep the directory private and outside Git; the database job does not prune these separate snapshots. Keep the original pair until the replacement has passed a real connection check.

To recover, leave the service stopped, preserve its current env and auth directory under new private names, then restore the env and auth directory from the **same** snapshot. Restore the auth directory to the absolute `FASTMCP_HOME` recorded in that env. Before starting, confirm `ONIGIRI_HOME` selects the intended current database, check the hostname and owner ID, and run `oni-mcp --env-file … --check-config`. Start with writes disabled and test the existing Claude connection. This restores authentication state only; it does not require rolling back the database.

A mismatched signing key and auth directory cannot recover the previous grants. If a matching pair is unavailable, deliberately configure fresh auth state and signing material and reconnect Claude. Restoring a local snapshot cannot make an upstream GitHub grant valid after GitHub has revoked it. Use a fresh sign-in in that case. Paired-file preservation has been specified here; recovery of a real issued grant remains an account acceptance check.

## Publish, verify and cut off access

First confirm the local `401`, review `tailscale funnel status --json` and `tailscale serve status --json`, and resolve any existing public HTTPS route conflict. Publish only the MCP listener.

```sh
tailscale funnel --bg 8767
tailscale funnel status --json
curl -sS -D - -o /dev/null https://tanners-mac-mini.tail1ff778.ts.net/mcp
curl -fsS https://tanners-mac-mini.tail1ff778.ts.net/.well-known/oauth-protected-resource/mcp
```

Check from outside the tailnet that the endpoint returns an OAuth challenge and publishes the matching HTTPS resource URL. In Claude, connect to the `/mcp` URL and complete the GitHub consent as the configured owner. Check discovery and reads with the acceptance store. Test web and mobile text separately from phone voice. Confirm the fresh live backup and verified restore before switching the env to the authoritative store. Confirm the live store with reads before adding `--allow-writes` to the reviewed service launch arguments. Keep approval enabled for each write tool during rollout.

There is no offline queue. If a write times out or the response is lost, check the result with search, item lookup or the local CLI before repeating it. A create may already have committed, and repeating it can duplicate the task or note. A status retry needs the current revision and remains subject to the core claim and completion rules.

To stop public access, turn off the exact Funnel mapping used above and confirm its removal. Leave any unrelated route in place. [Tailscale Funnel CLI](https://tailscale.com/docs/reference/tailscale-cli/funnel)

```sh
tailscale funnel --bg 8767 off
tailscale funnel status --json
```

For an immediate local stop, run `launchctl bootout gui/501/com.onigiri.mcp`. Confirm that `/mcp` is also unavailable from outside the tailnet. To revoke the account’s authorization, disconnect the Claude connector and revoke the specific GitHub app under Settings → Applications → Authorized OAuth Apps. Preserve protected auth state and the signing key for normal restarts. [GitHub OAuth revocation](https://docs.github.com/en/apps/oauth-apps/using-oauth-apps/reviewing-your-authorized-oauth-apps)
