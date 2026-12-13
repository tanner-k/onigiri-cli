"""Offline checks for workspace preparation. Uses temp folders and a local git only."""

import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import guard
import prep


class PrepTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.real = {"home": self.root / "real", "Onigiri store": self.root / "real" / "store"}
        self.seed = self.root / "seed"
        (self.seed / "src").mkdir(parents=True)
        (self.seed / "CLAUDE.md").write_text("Project rules.\n")
        (self.seed / "AGENTS.md").symlink_to("CLAUDE.md")
        (self.seed / "src" / "app.py").write_text("print('ok')\n")
        self.handoff = self.root / "handoff.md"
        self.handoff.write_text("# Handoff\n")

    def test_fresh_isolated_copy(self):
        paths = prep.prepare(self.seed, self.root / "md-1", "md", self.handoff, self.real)
        ws = paths["workspace"]
        self.assertEqual((ws / "src" / "app.py").read_text(), "print('ok')\n")
        self.assertTrue((ws / "AGENTS.md").is_symlink())
        self.assertEqual((ws / "HANDOFF.md").read_text(), "# Handoff\n")
        self.assertTrue((ws / ".git").is_dir())
        head = subprocess.run(["git", "-C", str(ws), "rev-parse", "--verify", "HEAD"], capture_output=True)
        self.assertNotEqual(head.returncode, 0)  # No history.
        self.assertTrue(all(paths[k].is_dir() for k in ("ONIGIRI_HOME", "HOME", "TMPDIR")))
        self.assertEqual(guard.check_workspace(ws, self.real), [])
        oni = prep.prepare(self.seed, self.root / "oni-1", "oni", None, self.real)
        self.assertFalse((oni["workspace"] / "HANDOFF.md").exists())
        with self.assertRaises(FileExistsError):
            prep.prepare(self.seed, self.root / "md-1", "md", self.handoff, self.real)

    def test_refuses_leaky_seeds_and_wrong_context(self):
        cases = {
            "git history": lambda: (self.seed / ".git").mkdir(),
            "credential": lambda: (self.seed / ".env").write_text("X=1\n"),
            "secret": lambda: (self.seed / "src" / "k.txt").write_text("sk-" + "x" * 30),
            "outside link": lambda: (self.seed / "out").symlink_to(self.root),
            "onigiri config": lambda: (self.seed / ".onigiri.toml").write_text("\n"),
            "onigiri tooling": lambda: (self.seed / "src" / "route.py").write_text("# Route Onigiri commands\n"),
        }
        for n, (name, make) in enumerate(cases.items()):
            with self.subTest(name):
                self.setUp()
                make()
                with self.assertRaises(SystemExit):
                    prep.prepare(self.seed, self.root / f"x{n}", "md", self.handoff, self.real)
                self.assertFalse((self.root / f"x{n}").exists())
        with self.assertRaisesRegex(SystemExit, "needs --handoff"):
            prep.prepare(self.seed, self.root / "y", "md", None, self.real)
        with self.assertRaisesRegex(SystemExit, "not a handoff file"):
            prep.prepare(self.seed, self.root / "z", "oni", self.handoff, self.real)


if __name__ == "__main__":
    unittest.main()
