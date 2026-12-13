"""Test the installed CLIs, with deliberately hostile ambient settings and no credentials."""

import json
import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import report

LAB = Path(__file__).resolve().parent


class WorkflowTests(unittest.TestCase):
    def test_offline_replay(self):
        with TemporaryDirectory() as folder:
            # Use the isolated Python even when the parent test runner is the oni repo's pytest.
            marker = "must-never-appear-in-the-report"
            process = subprocess.run(
                [str(LAB / ".venv/bin/python"), "run.py", "--out", folder],
                cwd=LAB,
                check=False,
                env={
                    "PATH": os.environ["PATH"],
                    "HOME": folder,
                    "LANGSMITH_TRACING": "true",
                    "LANGSMITH_ENDPOINT": "http://127.0.0.1:1",
                    "LANGSMITH_API_KEY": marker,
                    "LAB_VERSION": "invalid",
                },
                text=True,
                capture_output=True,
                timeout=120,
            )
            self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
            raw = (Path(folder) / "comparison.json").read_text()
            html = (Path(folder) / "comparison.html").read_text()
        for sensitive in (marker, str(LAB), folder, "api_key", "basePath", "providerResponse"):
            self.assertNotIn(sensitive, raw + html)
        data = json.loads(raw)
        self.assertTrue(data["synthetic"])
        self.assertEqual(data["model_calls"], 0)
        rows = data["rows"]
        self.assertEqual(len(rows), 12)
        self.assertEqual(len({r["example_id"] for r in rows}), 3)
        self.assertEqual(len({r["experiment"] for r in rows}), 4)
        self.assertEqual(len({r["run_id"] for r in rows}), 12)
        self.assertEqual(
            {(r["version"], r["arm"], r["phase"]) for r in rows if not r["passed"]},
            {("before", "oni", "change"), ("before", "md", "plan"), ("after", "md", "plan")},
        )
        for r in rows:
            self.assertEqual(r["passed"], all(r["checks"].values()))
        self.assertEqual(html, report.render(data))
        self.assertEqual(html.count("<details>"), 6)
        self.assertIn("4/6", html)
        self.assertIn("5/6", html)
        self.assertIn("Point 2 changed from (7.5, 0) to (8, 0)", html)
        self.assertIn("All 4 saved points matched", html)
        self.assertIn("Reload checked · No", html)
        self.assertIn("Layout verified · No", html)
        rows[0]["answer"] = "<script>not code</script>"
        self.assertIn("&lt;script&gt;not code", report.render(data))
