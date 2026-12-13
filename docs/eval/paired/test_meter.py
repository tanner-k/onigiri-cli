"""Offline checks for the meter shell. Runs /bin/sh locally with no sandbox and no model."""

import io
import json
import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

import guard
import meter


class MeterTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        root = Path(scratch.name).resolve()
        for name in ("ws", "home", "store"):
            (root / name).mkdir()
        self.log = root / "tools.jsonl"
        self.config = {
            "sandbox": [],
            "env": {"PATH": "/usr/bin:/bin", "HOME": str(root / "home"), "ONIGIRI_HOME": str(root / "store")},
            "cwd": str(root / "ws"),
            "log": str(self.log),
            "timeout": 5,
        }
        self.real = {"home": root / "real", "Onigiri store": root / "real" / "store"}

    def serve(self, *messages, **config):
        out = io.StringIO()
        lines = "".join(json.dumps(m) + "\n" for m in messages)
        meter.serve({**self.config, **config}, io.StringIO(lines + "not json\n"), out, allow_unsandboxed=True)
        return [json.loads(line) for line in out.getvalue().splitlines()]

    def call(self, n, command):
        return {"jsonrpc": "2.0", "id": n, "method": "tools/call", "params": {"name": "shell", "arguments": {"command": command}}}

    @mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "planted", "OPENAI_API_KEY": "planted"})
    def test_protocol_clean_env_log_and_timeout(self):
        replies = self.serve(
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            self.call(3, "pwd && env"),
            self.call(4, "exit 3"),
            {"jsonrpc": "2.0", "id": 5, "method": "resources/list"},
        )
        self.assertEqual([r["id"] for r in replies], [1, 2, 3, 4, 5])
        self.assertEqual(replies[0]["result"]["serverInfo"]["name"], "meter")
        self.assertEqual([t["name"] for t in replies[1]["result"]["tools"]], ["shell"])
        text = replies[2]["result"]["content"][0]["text"]
        self.assertTrue(text.startswith("exit 0\n" + self.config["cwd"]))
        self.assertNotIn("planted", text)
        self.assertIn("ONIGIRI_HOME=", text)
        self.assertTrue(replies[3]["result"]["isError"])
        self.assertEqual(replies[4]["error"]["code"], -32601)
        slow = self.serve(self.call(6, "sleep 30 & sleep 30"), timeout=0.3)
        self.assertEqual(slow[0]["result"]["content"][0]["text"], "exit 124\nTool timeout")
        logged = [json.loads(line) for line in self.log.read_text().splitlines()]
        self.assertEqual([e["exit"] for e in logged], [0, 3, 124])

    def test_long_output_keeps_start_and_end(self):
        reply = self.serve(self.call(1, "printf 'a%.0s' $(seq 9000); printf END"))
        text = reply[0]["result"]["content"][0]["text"]
        self.assertIn(" ... ", text)
        self.assertTrue(text.endswith("END"))

    def test_refuses_leaky_env_and_missing_sandbox(self):
        with self.assertRaisesRegex(SystemExit, "OPENAI_API_KEY"):
            meter.serve({**self.config, "env": {**self.config["env"], "OPENAI_API_KEY": "x"}}, io.StringIO(), io.StringIO(), True)
        with self.assertRaisesRegex(SystemExit, "sandbox command prefix"):
            meter.serve(self.config, io.StringIO(), io.StringIO())
        open_net = ["codex", "sandbox", "-P", "meter", "--"]
        self.assertTrue(guard.check_shell(self.config["env"], open_net, self.real))
        closed = open_net[:-1] + ["-c", "permissions.meter.network.enabled=false", "--"]
        self.assertEqual(guard.check_shell(self.config["env"], closed, self.real), [])
        real_store = {**self.config["env"], "ONIGIRI_HOME": str(self.real["Onigiri store"])}
        self.assertTrue(guard.check_shell(real_store, closed, self.real))


if __name__ == "__main__":
    unittest.main()
