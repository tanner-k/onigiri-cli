#!/bin/sh
# launchd retries crashes, but invalid configuration and occupied ports need repair.
set -eu
if [ "$#" -lt 3 ]; then
    printf '%s\n' 'MCP service requires runtime, environment, and log paths.' >&2
    exit 0
fi
runtime="$1"
env_file="$2"
log_file="$3"
shift 3
if ! "$runtime/bin/oni-mcp" --env-file "$env_file" --log-file "$log_file" --check-config "$@" >/dev/null; then
    exit 0
fi
if /usr/sbin/lsof -nP -iTCP:8767 -sTCP:LISTEN >/dev/null 2>&1; then
    printf '%s\n' 'MCP port 8767 is already occupied; resolve it before restarting.' >&2
    exit 0
fi
exec /usr/bin/caffeinate -is "$runtime/bin/oni-mcp" --env-file "$env_file" --log-file "$log_file" "$@"
