"""One-time check of the prompt Claude renders for an arm, against a local recorder. No model call.

    python3 prompt_check.py OUT --arm md --workspace WS --set NAME=VALUE ... -- claude -p ... < PROMPT
    python3 prompt_check.py OUT --compare OTHER_OUT

A loopback recorder answers like the Messages API with one short text reply. The Claude command
runs once, after the same isolation checks as a real capture, with ANTHROPIC_BASE_URL pointed at
the recorder and a dummy API key: no model is called, no quota is used and no real credential is
sent. Request bodies (never headers) go to OUT/requests.jsonl. The check fails when anything in the
Markdown arm's requests mentions Onigiri, any request holds a line of the operator's global
CLAUDE.md, or a request offers a tool besides the meter shell. Diagnostic only, never usage.
"""

import argparse
import difflib
import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import guard

ALLOWED_TOOLS = {"mcp__meter__shell", "DeferredToolPlaceholder"}  # The CLI's own never-called placeholder.
DUMMY_KEY = "recorder-only-not-a-key"
REPLY = "Recorded."


def message(model: str) -> dict:
    return {"id": "msg_recorder", "type": "message", "role": "assistant", "model": model,
            "content": [{"type": "text", "text": REPLY}], "stop_reason": "end_turn",
            "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1}}


def sse(model: str) -> bytes:
    start = {**message(model), "content": [], "stop_reason": None}
    events = [
        {"type": "message_start", "message": start},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": REPLY}},
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None}, "usage": {"output_tokens": 1}},
        {"type": "message_stop"},
    ]
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode()


def recorder(log: Path) -> ThreadingHTTPServer:
    """Loopback only. Saves each POST body, never its headers."""

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, body: bytes, kind: str = "application/json") -> None:
            self.send_response(200)
            self.send_header("content-type", kind)
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            self.reply(b"{}")

        def do_POST(self):
            path = self.path.split("?")[0]
            raw = self.rfile.read(int(self.headers.get("content-length") or 0))
            try:
                body = json.loads(raw)
            except ValueError:
                body = {"unparsed": raw.decode("utf-8", "replace")}
            with log.open("a", encoding="utf-8") as f:
                f.write(json.dumps({"path": path, "body": body}) + "\n")
            model = body.get("model", "recorder") if isinstance(body, dict) else "recorder"
            if path.endswith("/count_tokens"):
                self.reply(b'{"input_tokens": 1}')
            elif isinstance(body, dict) and body.get("stream"):
                self.reply(sse(model), "text/event-stream")
            else:
                self.reply(json.dumps(message(model)).encode())

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def strings(node):
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for value in node.values():
            yield from strings(value)
    elif isinstance(node, list):
        for value in node:
            yield from strings(value)


def findings(arm: str, requests: list[dict], global_md: str) -> list[str]:
    text = "\n".join(s for r in requests for s in strings(r["body"]))
    problems = [] if requests else ["Claude sent no request to the recorder"]
    if arm == "md" and guard.ONIGIRI.search(text):
        problems.append("Onigiri reached the Markdown arm's prompt")
    if any(line.strip() in text for line in global_md.splitlines() if len(line.strip()) >= 40):
        problems.append("the operator's global CLAUDE.md reached the prompt")
    tools = {
        t.get("name")
        for r in requests
        if isinstance(r["body"], dict)
        for t in r["body"].get("tools") or []
        if isinstance(t, dict)
    }
    if tools - ALLOWED_TOOLS:
        problems.append(f"extra tools offered: {sorted(map(str, tools - ALLOWED_TOOLS))}")
    return problems


def check(out: Path, arm: str, workspace: Path, arm_vars: dict, command: list[str],
          stdin=None, global_md: str | None = None, timeout: int = 180) -> list[str]:
    env, problems = guard.child_env(os.environ, arm_vars, "claude")
    problems += guard.check_isolation(arm, "claude", env, workspace, command)
    if problems:
        raise SystemExit("Refusing the prompt check:\n- " + "\n- ".join(problems))
    out.mkdir(mode=0o700)
    log = out / "requests.jsonl"
    log.touch()
    server = recorder(log)
    try:  # Diagnostic overrides, applied only after the guard passed.
        env.update(ANTHROPIC_BASE_URL=f"http://127.0.0.1:{server.server_address[1]}", ANTHROPIC_API_KEY=DUMMY_KEY)
        with (out / "stdout.log").open("wb") as o, (out / "stderr.log").open("wb") as e:
            done = subprocess.run(command, cwd=workspace, env=env, stdin=stdin, stdout=o, stderr=e, timeout=timeout, check=False)
    finally:
        server.shutdown()
        server.server_close()
    requests = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line.strip()]
    if global_md is None:
        path = guard.real_dirs()["claude home"] / "CLAUDE.md"
        global_md = path.read_text(encoding="utf-8") if path.is_file() else ""
    problems = findings(arm, requests, global_md)
    record = {"arm": arm, "exit_code": done.returncode, "requests": len(requests), "problems": problems}
    (out / "check.json").write_text(json.dumps(record, indent=2) + "\n")
    return problems


def rendered(out: Path) -> tuple[str, str]:
    """System prompt and messages of the first main-loop request."""
    for line in (out / "requests.jsonl").read_text(encoding="utf-8").splitlines():
        body = json.loads(line)["body"]
        if isinstance(body, dict) and body.get("messages"):
            return "\n".join(strings(body.get("system"))), "\n".join(strings(body["messages"]))
    return "", ""


def compare(a: Path, b: Path) -> list[str]:
    lines = []
    for name, x, y in zip(("system", "messages"), rendered(a), rendered(b), strict=True):
        diff = [d for d in difflib.unified_diff(x.splitlines(), y.splitlines(), lineterm="", n=0)
                if d[:1] in "+-" and d[:3] not in ("+++", "---")]
        lines.append(f"{name}: {len(diff)} differing line(s)")
        lines += [f"  {d[:160]}" for d in diff[:20]]
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("out", type=Path)
    parser.add_argument("--arm", choices=("md", "oni"))
    parser.add_argument("--workspace", type=Path)
    parser.add_argument("--set", action="append", default=[], metavar="NAME=VALUE")
    parser.add_argument("--compare", type=Path)
    argv = sys.argv[1:] if argv is None else argv
    cut = argv.index("--") if "--" in argv else len(argv)
    args, command = parser.parse_args(argv[:cut]), argv[cut + 1 :]
    if args.compare:
        print("\n".join(compare(args.out, args.compare)))
        return 0
    if not (args.arm and args.workspace and command) or any("=" not in p for p in args.set):
        parser.error("give --arm, --workspace, NAME=VALUE pairs and a command after --")
    problems = check(args.out, args.arm, args.workspace.resolve(), dict(p.split("=", 1) for p in args.set), command, sys.stdin)
    print("\n".join(problems) if problems else "Clean: nothing from Onigiri, global CLAUDE.md or extra tools.")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
