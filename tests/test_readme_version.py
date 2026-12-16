"""The README's own path to the plugin's copy of vc follows the plugin's version."""

import json
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# What these tests reach other than by an import, for scripts/dev/run_tests.py --changed: the manifest and the README
# it compares.
REACHES = [".claude-plugin/plugin.json", "README.md"]


class ReadmeVersion(unittest.TestCase):
    def test_the_cache_path_in_the_readme_names_this_version(self):
        with open(os.path.join(ROOT, ".claude-plugin", "plugin.json"), encoding="utf-8") as handle:
            version = json.load(handle)["version"]
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as handle:
            readme = handle.read()
        in_paths = re.findall(r"plugins/cache/voice-companion/voice-companion/([0-9][0-9.]*)/", readme)
        self.assertTrue(in_paths, "the README no longer shows the plugin's own copy of vc")
        self.assertEqual(set(in_paths), {version}, "raise the version in the README's path with the plugin's")
        in_words = re.findall(r"\((\d+\.\d+\.\d+) is the\s+version that", readme)
        self.assertEqual(in_words, [version], "the sentence before that path names another version")


if __name__ == "__main__":
    unittest.main()
