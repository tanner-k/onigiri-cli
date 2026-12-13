"""Offline checks for the prompt recorder. A fake `claude` posts to it with curl. No model call."""

import io
import json
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

import guard
import prompt_check

FAKE_CLAUDE = """#!/bin/sh
curl -s -X POST -H 'content-type: application/json' --data-binary @"$FAKE_BODY" "$ANTHROPIC_BASE_URL/v1/messages?beta=true" > reply.txt
grep -q message_stop reply.txt || exit 3
printf '{"type": "result", "subtype": "success", "result": "Recorded."}\\n'
"""
GLOBAL = "A distinctive global instruction line that is long enough to match."


@mock.patch.dict(guard.MANAGED, {"claude": (), "codex": ()})
class PromptCheckTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        for name in ("bin", "ws", "home", "store"):
            (self.root / name).mkdir()
        (self.root / "bin" / "claude").write_text(FAKE_CLAUDE)
        (self.root / "bin" / "claude").chmod(0o755)

    def run_check(self, name, arm="md", system="You are a coding agent.", tools=("mcp__meter__shell",), **extra):
        body = self.root / f"{name}.json"
        body.write_text(json.dumps({
            "model": "m", "stream": True, "system": [{"type": "text", "text": system}],
            "messages": [{"role": "user", "content": "Read HANDOFF.md and inspect the relevant files."}],
            "tools": [{"name": t} for t in tools],
        }))
        sets = {"PATH": f"{self.root / 'bin'}:/usr/bin:/bin", "CLAUDE_CONFIG_DIR": str(self.root / "home"),
                "ONIGIRI_HOME": str(self.root / "store"), "FAKE_BODY": str(body), **extra}
        command = ["claude", "-p", "--strict-mcp-config"]
        return prompt_check.check(self.root / name, arm, self.root / "ws", sets, command, global_md=GLOBAL)

    def test_clean_markdown_arm_passes_and_records_no_headers(self):
        self.assertEqual(self.run_check("clean"), [])
        saved = (self.root / "clean" / "requests.jsonl").read_text()
        self.assertEqual(json.loads(saved)["path"], "/v1/messages")
        for header in ("authorization", "x-api-key", prompt_check.DUMMY_KEY, "content-type"):
            self.assertNotIn(header, saved.lower())
        self.assertEqual(json.loads((self.root / "clean" / "check.json").read_text())["exit_code"], 0)

    def test_leaks_and_extra_tools_fail(self):
        self.assertTrue(self.run_check("oni", system="Onigiri orientation: run oni recall first."))
        self.assertEqual(self.run_check("oni-arm", arm="oni", system="Onigiri orientation."), [])
        self.assertTrue(self.run_check("global", system=f"Rules.\n{GLOBAL}\n"))
        self.assertTrue(self.run_check("tools", tools=("mcp__meter__shell", "Bash")))
        self.assertEqual(prompt_check.findings("md", [], ""), ["Claude sent no request to the recorder"])

    def test_refuses_before_launch_and_compares_arms(self):
        with self.assertRaisesRegex(SystemExit, "OPENAI_API_KEY"):
            self.run_check("refused", OPENAI_API_KEY="x")
        self.assertFalse((self.root / "refused").exists())
        argv = [str(self.root / "cli"), "--arm", "md", "--workspace", str(self.root / "ws"), "--set", "OPENAI_API_KEY=x",
                "--", "claude", "-p", "--strict-mcp-config", "--settings", "{}"]
        with self.assertRaisesRegex(SystemExit, "Refusing the prompt check"):
            prompt_check.main(argv)
        self.run_check("a", system="Line one.\nLine two.")
        self.run_check("b", arm="oni", system="Line one.\nOnigiri context.\nLine two.")
        self.assertEqual(prompt_check.compare(self.root / "a", self.root / "b")[:2],
                         ["system: 1 differing line(s)", "  +Onigiri context."])


if __name__ == "__main__":
    unittest.main()
