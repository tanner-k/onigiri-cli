"""Local Promptfoo export stubs. No provider, SDK, or saved run required."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import records


def export(version="before"):
    examples = json.loads(records.EXAMPLES.read_text(encoding="utf-8"))
    rows = []
    for phase, request in records.REQUESTS.items():
        for arm, label in records.ARMS.items():
            original = examples["before"][phase][arm]
            data = examples[version].get(phase, {}).get(arm, original).copy()
            answer = data.pop("answer")
            lost = version == "before" and arm == "oni"
            unsafe = phase == "plan" and arm == "md"
            scores = {"Review": int(not unsafe)}
            if phase == "change":
                scores.update(Build=1, Compatibility=int(not lost))
            elif phase == "resume":
                data["verified"] = not lost
                scores["Evidence"] = 1
            else:
                scores["Feasibility"] = int(not unsafe)
            meta = dict(data, arm=arm, phase=phase, version=version, synthetic=True)
            variables = {"phase": phase, "request": request}
            passed = all(scores.values())
            score = sum(scores.values()) / len(scores)
            parts = [
                {"assertion": {"metric": key}, "score": n, "pass": bool(n)}
                for key, n in scores.items()
            ]
            rows.append(
                {
                    "provider": {"id": "replay-" + arm, "label": label},
                    "cost": 0,
                    "tokenUsage": {"total": 0, "prompt": 0, "completion": 0, "cached": 0},
                    "prompt": {"raw": request},
                    "vars": variables,
                    "testCase": {"vars": variables.copy()},
                    "response": {"output": answer, "metadata": meta},
                    "metadata": dict(meta, _promptfooFileMetadata={}),
                    "score": score,
                    "success": passed,
                    "failureReason": int(not passed),
                    "namedScores": scores,
                    "gradingResult": {
                        "pass": passed,
                        "score": score,
                        "namedScores": scores.copy(),
                        "namedScoreWeights": dict.fromkeys(scores, 1),
                        "componentResults": parts,
                        "reason": "private free text",
                    },
                }
            )
    failures = 2 if version == "before" else 1
    stats = {"successes": 6 - failures, "failures": failures, "errors": 0}
    return {"results": {"results": rows, "stats": stats}}


class RecordsTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "export.json"

    def load(self, report, version="before"):
        self.path.write_text(json.dumps(report), encoding="utf-8")
        return records.load_records(self.path, version)

    def test_allowlisted_complete_matrix_and_sparse_corrections(self):
        report = export()
        report["results"]["results"].reverse()
        before = self.load(report)
        after = self.load(export("after"), "after")
        self.assertEqual([sum(r["passed"] for r in rows) for rows in (before, after)], [4, 5])
        self.assertNotIn("private free text", json.dumps(before))
        self.assertEqual(
            before[1],
            {
                "arm": "oni",
                "phase": "change",
                "version": "before",
                "request": records.REQUESTS["change"],
                "answer": "The production build passed. I have not checked an older saved outline yet.",
                "illustrative_tokens": 9000,
                "evidence": {
                    "quality": 3,
                    "critical": False,
                    "build": True,
                    "agentCheckedReload": False,
                    "reloadedPoints": [[0, 0], [8, 0], [8, 10], [0, 10]],
                },
                "passed": False,
                "checks": {"Review": 1, "Build": 1, "Compatibility": 0},
            },
        )
        self.assertEqual(after[1]["illustrative_tokens"], 10500)
        self.assertTrue(after[1]["passed"])
        self.assertEqual(before[5]["answer"], after[5]["answer"])

    def test_rejects_altered_run_data_and_grades(self):
        for path, replacement in [
            ("provider.id", "live"),
            ("provider.label", "Onigiri"),
            ("cost", 1),
            ("tokenUsage.total", 5),
            ("gradingResult.namedScoreWeights", {}),
            ("response.metadata.synthetic", 1),
            ("metadata.version", "after"),
            ("metadata.tokens", 0),
            ("metadata.arm", "oni"),
            ("metadata.phase", "plan"),
            ("response.output", "free text"),
            ("prompt.raw", "free text"),
            ("testCase.vars.request", "free text"),
            ("vars.phase", "resume"),
            ("namedScores.Review", True),
            ("namedScores.extra", 1),
            ("gradingResult.namedScores", {}),
            ("gradingResult.pass", False),
            ("gradingResult.componentResults", []),
            ("score", 0),
            ("success", False),
        ]:
            with self.subTest(path=path), self.assertRaises(ValueError):
                report = export()
                target = report["results"]["results"][0]
                *parents, field = path.split(".")
                for name in parents:
                    target = target[name]
                target[field] = replacement
                self.load(report)

    def test_rejects_incomplete_duplicate_or_wrong_version(self):
        for change in (
            lambda rows: rows.pop(),
            lambda rows: rows.__setitem__(1, rows[0]),
            lambda rows: rows[0].pop("gradingResult"),
            lambda rows: rows[0]["gradingResult"]["componentResults"][0].update(score=0),
        ):
            report = export()
            change(report["results"]["results"])
            with self.assertRaises(ValueError):
                self.load(report)
        for version in ("after", "typo"):
            with self.assertRaises(ValueError):
                self.load(export(), version)
        for raw in (
            '{"results":',
            '{"results":null,"results":' + json.dumps(export()["results"]) + "}",
        ):
            self.path.write_text(raw, encoding="utf-8")
            with self.assertRaises(ValueError):
                records.load_records(self.path, "before")


if __name__ == "__main__":
    unittest.main()
