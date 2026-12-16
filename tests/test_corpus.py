#!/usr/bin/env python3
"""The sample corpus: each reply must sound exactly as recorded.

The samples are final replies as an agent writes them, in English and in
Japanese: literals in code marks, a list, a heading, a table, a block of code.
What is recorded is what the plugin reads in Read mode: the whole reply, spoken
by the engine's rules. A failure means a rule changed what is spoken, in the
pinned engine. If that was intended, run `python3 scripts/update_corpus.py` and
review the diff.
"""
import glob
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# What these tests reach other than by an import, for scripts/dev/run_tests.py --changed: the corpus scripts and the
# corpus they read.
REACHES = ["scripts", "tests/corpus"]
sys.path[:0] = [ROOT, os.path.join(ROOT, "vendor"), os.path.join(ROOT, "scripts")]
from voice_companion import defects  # noqa: E402
import update_corpus  # noqa: E402

CORPUS = os.path.join(ROOT, "tests", "corpus")


class CorpusTest(unittest.TestCase):
    def samples(self):
        paths = sorted(glob.glob(os.path.join(CORPUS, "*.md")))
        self.assertGreaterEqual(len(paths), 5)
        return paths

    def test_samples_sound_as_recorded(self):
        for path in self.samples():
            with open(path, encoding="utf-8") as handle:
                source = handle.read()
            with open(path[:-3] + ".spoken.txt", encoding="utf-8") as handle:
                expected = handle.read()
            self.assertEqual(update_corpus.layout(update_corpus.spoken(source)), expected,
                             os.path.basename(path))

    def test_samples_have_no_generic_defects(self):
        for path in self.samples():
            with open(path, encoding="utf-8") as handle:
                source = handle.read()
            found = defects.find(update_corpus.spoken(source), source)
            self.assertFalse(found["any"], (os.path.basename(path), found))

    def test_developer_scripts_run(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        env = dict(os.environ, VC_HOME=home.name)
        preview = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "preview.py"),
                                  "--text", "Run `make test` now."], capture_output=True, text=True, timeout=20,
                                 env=env)
        self.assertEqual(preview.returncode, 0, preview.stderr)
        self.assertIn("Run make test now.", preview.stdout)
        lint = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "corpus_lint.py"),
                               os.path.join(ROOT, "tests", "corpus", "missing.jsonl")],
                              capture_output=True, text=True, timeout=20, env=env)
        self.assertEqual(lint.returncode, 0, lint.stderr)
        self.assertIn("Corpus: 0 blocks", lint.stdout)

    def test_the_whole_reply_is_read_from_its_first_sentence_to_its_last(self):
        plain = defects.plain(update_corpus.spoken(self.sample("01-a-fix-with-paths-and-a-list.md")))
        self.assertTrue(plain.startswith("The login bug is fixed and all tests pass."), plain[:80])
        self.assertTrue(plain.endswith("then push the branch when you are ready."), plain[-80:])

    def test_a_heading_is_read_as_its_words_between_pauses(self):
        spoken = update_corpus.spoken(self.sample("02-a-heading-and-a-table.md"))
        self.assertIn("[[slnc 900]] Checks [[slnc 450]]", spoken)
        self.assertNotIn("#", spoken)

    def sample(self, name):
        with open(os.path.join(CORPUS, name), encoding="utf-8") as handle:
            return handle.read()


if __name__ == "__main__":
    unittest.main()
