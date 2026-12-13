"""A metered, sandboxed shell for paired runs: an MCP stdio server with one tool, `shell`.

Each call runs `/usr/bin/env -i <agent env> /bin/sh -c COMMAND` behind the configured sandbox
prefix (for example `codex sandbox -P meter -c ... --`), in the workspace, with a time limit that
kills the whole process group. It appends {command, exit} to the log. guard.check_shell must pass
before the server answers anything.

    python3 meter.py CONFIG.json
    CONFIG: {"sandbox": [...], "env": {...}, "cwd": "...", "log": "...", "timeout": 210}
"""

import json
import os
import signal
import subprocess
import sys
from pathlib import Path

import guard

LIMIT, HEAD, TAIL = 8500, 2600, 5650  # Long output keeps its start and its end.
TOOL = {
    "name": "shell",
    "description": "Run a shell command inside the offline project to read, update and test files. "
    "Use shell redirection for writes. Each invocation starts in the same project root.",
    "inputSchema": {"type": "object", "properties": {"command": {"type": "string"}}, "required": ["command"]},
}


def run(config: dict, command: str) -> dict:
    argv = [*config["sandbox"], "/usr/bin/env", "-i", *(f"{k}={v}" for k, v in config["env"].items())]
    proc = subprocess.Popen(
        [*argv, "/bin/sh", "-c", command],
        cwd=config["cwd"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        start_new_session=True,
        text=True,
    )
    try:
        out, _ = proc.communicate(timeout=config.get("timeout", 210))
        code = proc.returncode
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)  # Background children die with the call.
        except ProcessLookupError:
            pass
        proc.communicate()
        code, out = 124, "Tool timeout"
    with Path(config["log"]).open("a", encoding="utf-8") as log:
        log.write(json.dumps({"command": command, "exit": code}) + "\n")
    text = out if len(out) < LIMIT else f"{out[:HEAD]} ... {out[-TAIL:]}"
    return {"content": [{"type": "text", "text": f"exit {code}\n{text}"}], "isError": code != 0}


def handle(config: dict, message: dict) -> dict:
    method, params = message.get("method"), message.get("params") or {}
    if method == "initialize":
        return {
            "protocolVersion": params.get("protocolVersion", "2025-06-18"),
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "meter", "version": "1.0"},
        }
    if method == "tools/list":
        return {"tools": [TOOL]}
    if method == "tools/call" and params.get("name") == "shell":
        command = (params.get("arguments") or {}).get("command")
        if not isinstance(command, str):
            raise ValueError("command must be a string")
        return run(config, command)
    if method == "ping":
        return {}
    raise LookupError(f"unknown method {method}")


def serve(config: dict, stdin, stdout, allow_unsandboxed: bool = False) -> None:
    """Answer JSON-RPC requests line by line. Refuses to start on a leaky environment."""
    problems = guard.check_shell(config["env"], config["sandbox"])
    if allow_unsandboxed:  # Offline tests only.
        problems = [p for p in problems if "sandbox command prefix" not in p]
    if problems:
        raise SystemExit("Refusing to serve the shell:\n- " + "\n- ".join(problems))
    for line in stdin:
        try:
            message = json.loads(line)
        except ValueError:
            continue
        if not isinstance(message, dict) or "id" not in message:
            continue  # Notifications get no reply.
        reply = {"jsonrpc": "2.0", "id": message["id"]}
        try:
            reply["result"] = handle(config, message)
        except LookupError as exc:
            reply["error"] = {"code": -32601, "message": str(exc)}
        except (ValueError, OSError) as exc:
            reply["error"] = {"code": -32602, "message": str(exc)}
        stdout.write(json.dumps(reply) + "\n")
        stdout.flush()


if __name__ == "__main__":
    serve(json.loads(Path(sys.argv[1]).read_text(encoding="utf-8")), sys.stdin, sys.stdout)
