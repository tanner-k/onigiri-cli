"""Offline checks for the public/private split."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import publish_check

HERE = Path(__file__).resolve().parent
HELD_LINE = "The two views of one panel count as one physical piece in this check."


class PublishCheckTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.public = Path(scratch.name) / "public"
        self.private = Path(scratch.name) / "private"
        (self.private / "heldout").mkdir(parents=True)
        (self.private / "heldout" / "evaluator.md").write_text(f"# Checks\n{HELD_LINE}\n")
        self.public.mkdir()
        (self.public / "README.md").write_text("Loopback stub at http://127.0.0.1:1 only.\n")

    def test_key_prefix_inside_a_word_is_not_a_secret(self):
        # Next.js build traces name task-async-storage-instance.js; a real key starts its own token.
        self.assertIsNone(publish_check.SECRET.search("dist/server/app-render/task-async-storage-instance.js"))
        self.assertIsNotNone(publish_check.SECRET.search("KEY=" + "sk-" + "ant-" + "a" * 24))

    def test_secret_after_an_escaped_newline_is_caught(self):
        # JSON writes a newline as backslash-n, so a secret can follow the letter n.
        key = "sk-" + "ant-" + "A" * 30
        self.assertIsNotNone(publish_check.SECRET.search('"first line\\n' + key + '"'))
        pem = "-----BEGIN " + "PRIVATE KEY-----"
        self.assertIsNotNone(publish_check.SECRET.search('"-----END CERTIFICATE-----\\n' + pem + '"'))

    def check(self, name, body):
        path = self.public / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body)
        found = publish_check.findings(self.public, self.private)
        path.unlink()
        return found

    def test_clean_tree_passes(self):
        self.assertEqual(publish_check.findings(self.public, self.private), [])

    def test_private_files_held_out_content_and_secrets_fail(self):
        cases = {
            "results/run.json": "{}",
            "study/schedule.csv": "id,arm\n",
            "grades.lock": "{}",
            "auth.json": "{}",
            "notes.md": f"Copied: {HELD_LINE}\n",
            "copy.md": f"# Checks\n{HELD_LINE}\n",
            "HMU.md": "## Evaluator only\n",
            "token.md": "oni_" + "a" * 40,
            "key.md": "sk-" + "b" * 30,
            "path.md": "/" + "Users/someone/coding\n",
            "mail.md": "someone" + "@" + "mail.test.org\n",
            "ip.md": ".".join(["10", "1", "2", "3"]),
        }
        for name, body in cases.items():
            with self.subTest(name):
                self.assertTrue(self.check(name, body), name)

    def test_the_public_harness_itself_is_clean(self):
        self.assertEqual(publish_check.findings(HERE), [])


if __name__ == "__main__":
    unittest.main()
