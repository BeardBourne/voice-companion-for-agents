#!/usr/bin/env python3
"""Tests for the metadata-only MessageDisplay trace and its report."""
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# What these tests reach other than by an import, for scripts/dev/run_tests.py --changed: nothing but the scripts it
# starts by their file names.
REACHES = []
TRACE = os.path.join(ROOT, "scripts", "dev", "trace_hook.py")
REPORT = os.path.join(ROOT, "scripts", "dev", "trace_report.py")


def _run_trace(payload, trace_dir, async_flag=True):
    env = dict(os.environ)
    env["VC_TRACE_DIR"] = trace_dir
    if async_flag:
        env["VC_TRACE_ASYNC"] = "1"
    else:
        env.pop("VC_TRACE_ASYNC", None)
    return subprocess.run(
        [sys.executable, TRACE],
        input=payload,
        text=True,
        capture_output=True,
        env=env,
        timeout=10,
    )


class TraceHookTest(unittest.TestCase):
    def test_records_metadata_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            payload = json.dumps(
                {
                    "hook_event_name": "MessageDisplay",
                    "session_id": "sess-1",
                    "turn_id": "turn-1",
                    "message_id": "msg-1",
                    "index": 0,
                    "final": False,
                    "delta": "secret text that must not be stored\n",
                    "cwd": "/tmp/project",
                    "transcript_path": "/tmp/project/transcript.jsonl",
                }
            )
            result = _run_trace(payload, tmp)
            self.assertEqual(result.returncode, 0, result.stderr)
            path = os.path.join(tmp, "sess-1.jsonl")
            self.assertTrue(os.path.exists(path))
            with open(path, encoding="utf-8") as handle:
                record = json.loads(handle.readline())
            self.assertEqual(record["delta_chars"], len("secret text that must not be stored\n"))
            self.assertEqual(record["delta_lines"], 1)
            self.assertFalse(record["delta_ends_mid_line"])
            self.assertEqual(record["index"], 0)
            self.assertFalse(record["final"])
            self.assertTrue(record["async"])
            self.assertNotIn("secret", json.dumps(record))
            if os.name != "nt":
                self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)

    def test_ignores_other_events_and_bad_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            for payload in ("not json", json.dumps({"hook_event_name": "Stop"})):
                result = _run_trace(payload, tmp)
                self.assertEqual(result.returncode, 0)
            self.assertEqual(os.listdir(tmp), [])

    def test_report_groups_and_checks_indices(self):
        with tempfile.TemporaryDirectory() as tmp:
            rows = [
                {
                    "event": "MessageDisplay",
                    "hook_start": 100.0,
                    "duration_ms": 2.0,
                    "async": True,
                    "session_id": "sess-1",
                    "turn_id": "turn-1",
                    "message_id": "msg-1",
                    "index": i,
                    "final": i == 2,
                    "delta_chars": 10 * (i + 1),
                }
                for i in range(3)
            ]
            with open(os.path.join(tmp, "sess-1.jsonl"), "w", encoding="utf-8") as handle:
                for row in rows:
                    handle.write(json.dumps(row) + "\n")
            result = subprocess.run(
                [sys.executable, REPORT, "--dir", tmp, "--json"],
                text=True,
                capture_output=True,
                timeout=10,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            data = json.loads(result.stdout)
            self.assertEqual(data["messages"], 1)
            summary = data["shown"][0]
            self.assertEqual(summary["batches"], 3)
            self.assertTrue(summary["index_ok"])
            self.assertEqual(summary["final_count"], 1)
            self.assertEqual(summary["chars"], 60)


if __name__ == "__main__":
    unittest.main()
