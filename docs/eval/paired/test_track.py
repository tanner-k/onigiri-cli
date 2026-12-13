"""Offline checks for the paired-run worksheet. All model responses are fixtures."""

import io
import json
import os
import re
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import mock

import grading
import guard
import track

FAKE_CLAUDE = """#!/bin/sh
if [ "$1" = auth ]; then
  printf '{"loggedIn": true, "authMethod": "claude.ai", "apiProvider": "firstParty", "subscriptionType": "pro", "configDirectory": "%s"}\\n' "$CLAUDE_CONFIG_DIR"
  exit 0
fi
env > child-env.txt
printf '{"type": "result", "subtype": "success", "is_error": false, "num_turns": 1, "result": "Answer from the agent.", "modelUsage": {"fake": {}}, "usage": {"input_tokens": 400, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 50, "output_tokens": 100}}\\n'
"""
LEAKY = {
    "ANTHROPIC_API_KEY": "x",
    "ANTHROPIC_BASE_URL": "http://127.0.0.1:9",
    "GEMINI_API_KEY": "x",
    "GOOGLE_GENERATIVE_AI_API_KEY": "x",
    "OPENAI_API_KEY": "x",
}


class TrackerTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.scratch = Path(scratch.name).resolve()
        self.root = self.scratch / "pilot"
        self.study(self.root)
        self.args = SimpleNamespace(directory=self.root)
        self.plan = json.loads((self.root / "plan.json").read_text())
        self.rows = track.read_schedule(self.root)

    def study(self, root, **budget):
        args = SimpleNamespace(
            directory=root, jobs=["hmu", "other"], seed=145, model="fake", repeats=3, cli="claude",
            max_runs=budget.get("max_runs", 40), max_tokens=budget.get("max_tokens", 10**6),
            max_run_seconds=600, extra_usage_off=budget.get("extra_usage_off", True),
        )
        with redirect_stdout(io.StringIO()):
            track.init(args)

    def record(self, name, tokens=100, **changes):
        """Usage whose tokens excluding cache reads equal `tokens`."""
        path = self.root / name
        path.mkdir(exist_ok=True)
        result = {
            "type": "result",
            "subtype": "success",
            "is_error": False,
            "num_turns": 2,
            "result": f"answer {name}",
            "modelUsage": {"fake": {}},
            "usage": {
                "input_tokens": tokens - 7,
                "cache_creation_input_tokens": 2,
                "cache_read_input_tokens": 3,
                "output_tokens": 5,
            },
            "total_cost_usd": 0.25,
        }
        result.update(changes)
        (path / "result.json").write_text(json.dumps(result))
        (path / "process.json").write_text('{"status":"ok","exit_code":0}')
        return track.measure(path, "fake")

    def grades(self):
        return grading.read_csv(self.root / "grades.csv")

    def save(self, grades, graders=({"grader": "human-1", "kind": "human"},)):
        grading.write_csv(self.root / "grades.csv", grades, list(grades[0]))
        rows = [dict(dict.fromkeys(grading.GRADER_FIELDS, ""), **g) for g in graders]
        grading.write_csv(self.root / "graders.csv", rows, grading.GRADER_FIELDS)

    def passing(self, grade, phase):
        grade.update(quality="3", critical="no", grader="human-1")
        if phase == "change":
            grade.update(gate="pass", build="pass", hidden="pass", regression="yes")

    def lock(self, key=None):
        with redirect_stdout(io.StringIO()):
            track.lock(SimpleNamespace(directory=self.root, answer_key=key))

    def report(self):
        with redirect_stdout(io.StringIO()) as out:
            track.report(self.args)
        return out.getvalue()

    def test_ids_are_random_and_the_mapping_stays_private(self):
        self.assertEqual(len({r["id"] for r in self.rows}), 36)
        for r in self.rows:
            self.assertRegex(r["id"], r"^[0-9a-f]{8}$")
        for a, b in zip(self.rows[::2], self.rows[1::2], strict=True):
            self.assertEqual({a["arm"], b["arm"]}, {"oni", "md"})
            for key in ("job", "repeat", "phase"):
                self.assertEqual(a[key], b[key])
        sheet = (self.root / "grades.csv").read_text()
        self.assertNotIn("arm", sheet.splitlines()[0])
        self.assertIsNone(re.search(r"\b(oni|md)\b", sheet))
        self.assertEqual([g["id"] for g in self.grades()], sorted(r["id"] for r in self.rows))
        other = self.scratch / "again"
        self.study(other)
        again = track.read_schedule(other)
        self.assertEqual([r["slot"] for r in again], [r["slot"] for r in self.rows])
        self.assertFalse({r["id"] for r in again} & {r["id"] for r in self.rows})

    def test_usage_stays_hidden_until_grades_are_locked(self):
        self.record(self.rows[0]["id"])
        with self.assertRaisesRegex(SystemExit, "not locked"):
            self.report()
        self.assertFalse((self.root / "results.csv").exists())
        grades = self.grades()
        for g in grades:
            if g["id"] == self.rows[0]["id"]:
                self.passing(g, self.rows[0]["phase"])
        self.save(grades)
        self.lock()
        self.assertIn("tokens excl. cache reads", self.report())
        with self.assertRaisesRegex(SystemExit, "already locked"):
            self.lock()
        with (self.root / "grades.csv").open("a") as f:
            f.write("\n")
        with self.assertRaisesRegex(SystemExit, "changed after locking"):
            self.report()

    def test_primary_metric_per_accepted_change_and_paired_differences(self):
        by_id = {r["id"]: r for r in self.rows}
        grades = self.grades()
        for grade in grades:
            row = by_id[grade["id"]]
            counts = (100, 200, 400)
            if row["arm"] == "oni":
                counts = (75, 20, 500) if row["job"] == "hmu" else (85, 170, 340)
            self.record(row["id"], counts[row["repeat"] - 1])
            self.passing(grade, row["phase"])
            if row["slot"] == "hmu-r2-oni-change":
                grade["hidden"] = "fail"
        self.save(grades)
        self.lock()
        report = self.report()
        self.assertIn("no pass threshold", report)
        self.assertIn("oni: 5 accepted, 1 failed, 0 unresolved of 6; 0 critical", report)
        self.assertIn("tokens excl. cache reads per accepted change: 238 (all attempts 1190)", report)
        self.assertIn("tokens excl. cache reads per accepted change: 233.333 (all attempts 1400)", report)
        self.assertIn("hmu paired difference when both accepted, % of md: 0 [-25..25] (2/3)", report)
        self.assertIn("other paired difference when both accepted, % of md: 15 [15..15] (3/3)", report)
        self.assertIn("hmu paired difference when both accepted, % of md: 25 [-25..90] (3/3)", report)
        self.assertIn("hidden: 5 pass, 1 fail, 0 unresolved", report)
        self.assertIn("handoff quality 3 [3..3] (6/6)", report)
        self.assertNotRegex(report.lower(), r"\b(win|winner|favou?rs?)\b")

    def test_lock_validates_grades_and_grader_identity_and_usage(self):
        row = self.rows[0]
        self.record(row["id"])
        grades = self.grades()
        target = next(g for g in grades if g["id"] == row["id"])
        self.save(grades)
        with self.assertRaisesRegex(SystemExit, "name the grader"):
            self.lock()
        self.passing(target, row["phase"])
        target["grader"] = "judge-1"
        self.save(grades, [{"grader": "judge-1", "kind": "llm", "model": "some-model"}])
        with self.assertRaisesRegex(SystemExit, "token counts"):
            self.lock()
        pending = next(g for g in grades if g["id"] == self.rows[1]["id"])
        pending["quality"] = "4"
        self.save(grades, [{"grader": "judge-1", "kind": "llm", "model": "m", "input_tokens": "900", "output_tokens": "80"}])
        with self.assertRaisesRegex(SystemExit, "not captured"):
            self.lock()
        pending["quality"] = ""
        self.save(grades, [{"grader": "judge-1", "kind": "llm", "model": "m", "input_tokens": "900", "output_tokens": "80"}])
        self.lock()
        self.assertTrue((self.root / "grades.lock").exists())

    def test_invented_duplicated_or_dropped_pieces_are_critical(self):
        self.assertEqual(grading.piece_errors(["leg"], ["leg"]), [])
        self.assertEqual(grading.piece_errors(["leg"], ["leg", "leg"]), ["duplicated leg"])
        self.assertEqual(grading.piece_errors(["leg", "remnant"], ["leg", "?shirt"]), ["invented ?shirt", "dropped remnant"])
        resume = next(r for r in self.rows if r["phase"] == "resume")
        plan = next(r for r in self.rows if r["phase"] == "plan")
        key = self.scratch / "pieces.json"
        key.write_text(json.dumps({resume["job"]: {"resume": {"leg": "one leg, two photos"}, "plan": {"leg": "", "remnant": ""}}}))
        for row in (resume, plan):
            self.record(row["id"])
        grades = self.grades()
        for g in grades:
            if g["id"] in (resume["id"], plan["id"]):
                self.passing(g, "resume")
                g["quality"] = "4"
        next(g for g in grades if g["id"] == resume["id"])["pieces"] = "leg;leg"
        self.save(grades)
        with self.assertRaisesRegex(SystemExit, "list the physical pieces"):
            self.lock(key)
        next(g for g in grades if g["id"] == plan["id"])["pieces"] = "leg; remnant"
        self.save(grades)
        self.lock(key)
        locked = {g["id"]: g for g in self.grades()}
        self.assertEqual(locked[resume["id"]]["critical"], "yes")
        self.assertIn("duplicated leg", locked[resume["id"]]["notes"])
        self.assertEqual(locked[plan["id"]]["critical"], "no")
        self.report()
        results = {r["id"]: r for r in grading.read_csv(self.root / "results.csv")}
        self.assertEqual((results[resume["id"]]["outcome"], results[plan["id"]]["outcome"]), ("fail", "pass"))

    def test_blind_packet_holds_answers_by_random_id_only(self):
        row = self.rows[0]
        self.record(row["id"])
        (self.root / row["id"] / "blind").mkdir()
        (self.root / row["id"] / "blind" / "patch.diff").write_text("+fix\n")
        out = self.scratch / "packet"
        with redirect_stdout(io.StringIO()):
            track.blind(SimpleNamespace(directory=self.root, out=out))
        self.assertEqual(sorted(p.name for p in (out / row["id"]).iterdir()), ["answer.md", "patch.diff"])
        self.assertEqual((out / row["id"] / "answer.md").read_text(), f"answer {row['id']}")
        names = {p.name for p in out.rglob("*")}
        self.assertFalse(names & {"result.json", "process.json", "schedule.csv", "stderr.log", "plan.json"})
        with self.assertRaises(FileExistsError):
            track.blind(SimpleNamespace(directory=self.root, out=out))

    def capture_args(self, row, name, home, seconds=30):
        ws, store = self.scratch / f"ws-{name}", self.scratch / f"store-{name}"
        ws.mkdir()
        store.mkdir()
        sets = [f"PATH={self.bin}:/usr/bin:/bin", f"CLAUDE_CONFIG_DIR={home}", f"ONIGIRI_HOME={store}"]
        command = ["claude", "-p", "--strict-mcp-config", "--output-format", "json"]
        return SimpleNamespace(directory=self.root / row["id"], seconds=seconds, workspace=ws, set=sets, command=command)

    def capture(self, args):
        with redirect_stdout(io.StringIO()) as out:
            code = track.capture(args)
        return code, out.getvalue()

    @mock.patch.dict(guard.MANAGED, {"claude": (), "codex": ()})
    @mock.patch.dict(os.environ, LEAKY)
    def test_capture_runs_only_with_an_allowlisted_env_and_stops_at_the_budget(self):
        self.bin = self.scratch / "bin"
        self.bin.mkdir()
        (self.bin / "claude").write_text(FAKE_CLAUDE)
        (self.bin / "claude").chmod(0o755)
        home = self.scratch / "md-home"
        home.mkdir()
        md = [r for r in self.rows if r["arm"] == "md"]
        oni = next(r for r in self.rows if r["arm"] == "oni")
        with self.assertRaisesRegex(SystemExit, "not a scheduled ID"):
            track.capture(SimpleNamespace(**{**vars(self.capture_args(md[0], "x", home)), "directory": self.root / "nope"}))
        first = self.capture_args(md[0], "a", home)
        self.assertEqual(self.capture(first)[0], 0)
        seen = dict(line.split("=", 1) for line in (first.workspace / "child-env.txt").read_text().splitlines() if "=" in line)
        self.assertFalse(set(LEAKY) & set(seen))
        self.assertEqual(seen["CLAUDE_CONFIG_DIR"], str(home))
        self.assertEqual(track.measure(first.directory, "fake")["tokens_excl_cache_reads"], 500)
        again = self.capture_args(md[1], "b", home)
        again.workspace = first.workspace
        with self.assertRaisesRegex(SystemExit, "workspace was already used"):
            track.capture(again)
        with self.assertRaisesRegex(SystemExit, "CLAUDE_CONFIG_DIR was already used"):
            track.capture(self.capture_args(oni, "c", home))
        budget = json.loads((self.root / "budget.json").read_text())
        (self.root / "budget.json").write_text(json.dumps(dict(budget, max_tokens_excl_cache_reads=1000)))
        code, out = self.capture(self.capture_args(md[1], "d", home))
        self.assertEqual(code, 0)
        self.assertIn("Budget stop", out)
        with self.assertRaisesRegex(SystemExit, "token budget reached"):
            track.capture(self.capture_args(md[2], "e", home))
        (self.root / "budget.json").write_text(json.dumps(dict(budget, extra_usage_off=False)))
        with self.assertRaisesRegex(SystemExit, "extra usage"):
            track.capture(self.capture_args(md[2], "f", home))
        (self.root / "budget.json").write_text(json.dumps(dict(budget, paid_usd=5)))
        with self.assertRaisesRegex(SystemExit, "paid_usd must be exactly 0"):
            track.capture(self.capture_args(md[2], "g", home))
        (self.root / "budget.json").unlink()
        with self.assertRaisesRegex(SystemExit, "max_runs must be a positive whole number"):
            track.capture(self.capture_args(md[2], "h", home))
        self.assertFalse((self.root / md[2]["id"]).exists())

    def test_cli_passes_the_command_after_the_separator(self):
        argv = ["capture", str(self.root / "nope"), "30", "--workspace", str(self.scratch), "--set", "A=B",
                "--", "claude", "-p", "--strict-mcp-config", "--settings", "{}"]
        with self.assertRaisesRegex(SystemExit, "not a scheduled ID"):
            track.main(argv)
        self.assertEqual(track.split(argv)[1], argv[argv.index("--") + 1 :])

    def test_timeout_is_preserved(self):
        path = self.root / self.rows[0]["id"]
        command = [sys.executable, "-c", "import time; time.sleep(10)"]
        meta = track.launch(command, path, 0.1, {"PATH": os.defpath}, None, {})
        self.assertEqual(meta["status"], "timeout")
        with self.assertRaises(FileExistsError):
            track.launch(command, path, 0.1, {"PATH": os.defpath}, None, {})
        measured = track.measure(path, "fake")
        self.assertEqual((measured["status"], track.outcome(measured)), ("timeout", "fail"))
        self.assertIsNone(track.spent(self.root, self.plan)[1])

    def test_missing_usage_is_unknown(self):
        name = self.rows[0]["id"]
        for usage in (dict.fromkeys(track.TOKENS, 0), {"input_tokens": 10}):
            measured = self.record(name, usage=usage)
            self.assertIsNone(measured["tokens"])
            self.assertIsNone(measured["tokens_excl_cache_reads"])

    def test_follow_up_quality_and_critical_errors(self):
        row = {"status": "ok", "phase": "plan", "quality": "4", "critical": "no"}
        self.assertEqual(track.outcome(row), "pass")
        self.assertEqual(track.outcome(dict(row, quality="2")), "fail")
        self.assertEqual(track.outcome(dict(row, critical="yes")), "fail")

    def test_errors_and_unplanned_captures(self):
        self.assertEqual(track.outcome(self.record("extra", is_error=True)), "fail")
        self.assertEqual(track.outcome(self.record("extra", modelUsage={"other": {}})), "check")
        self.assertEqual(track.outcome(self.record("extra", num_turns=None)), "check")
        self.lock()
        with self.assertRaisesRegex(SystemExit, "Unplanned"):
            self.report()

    def codex_result(self, name, *, requested="fake", cached=70, duplicate=False):
        path = self.root / name
        path.mkdir(exist_ok=True)
        meta = {"requested_model": requested, "status": "ok", "exit_code": 0}
        (path / "process.json").write_text(json.dumps(meta))
        events = [
            {"type": "thread.started"},
            {"type": "turn.started"},
            {"type": "item.completed", "item": {"type": "agent_message", "text": "ok"}},
            {
                "type": "turn.completed",
                "usage": {
                    "input_tokens": 100,
                    "cached_input_tokens": cached,
                    "output_tokens": 20,
                    "reasoning_output_tokens": 10,
                },
            },
        ]
        if duplicate:
            events.append(events[-1])
        (path / "result.json").write_text("".join(json.dumps(e) + "\n" for e in events))
        return track.measure(path, "fake", "codex")

    def test_codex_keeps_subsets_and_model_provenance_separate(self):
        result = self.codex_result("one")
        self.assertEqual((result["tokens"], result["tokens_excl_cache_reads"], result["turns"]), (120, 50, 1))
        self.assertEqual((result["models"], result["requested_model"], result["cache_share"]), ("", "fake", 0.7))
        self.assertIsNone(result["estimated_usd"])
        self.assertEqual(grading.final_text(self.root / "one", "codex"), "ok")
        self.assertEqual(self.codex_result("two", requested="other")["status"], "check_model")
        self.assertIsNone(self.codex_result("three", cached=101)["tokens"])
        self.assertEqual(self.codex_result("four", duplicate=True)["status"], "invalid_result")


if __name__ == "__main__":
    unittest.main()
