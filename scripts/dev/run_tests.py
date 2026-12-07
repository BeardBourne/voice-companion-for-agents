#!/usr/bin/env python3
"""Run the test modules in parallel: every module in its own process, sharded over the cores.

Each test isolates itself (a temporary home, its own socket), so modules do not
see each other and can run at once. The output is merged into one summary; a
failing module is shown whole.

  scripts/dev/run_tests.py                  every test module, parallel
  scripts/dev/run_tests.py tests.test_cues  only these modules (during work)
  scripts/dev/run_tests.py --jobs 4         fewer processes
  scripts/dev/run_tests.py --serial         the old way, one process, for a flaky day

During work, run the modules a change touches; before a pin or a release, run
everything.
"""
import argparse
import glob
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def modules():
    """Every test module, the biggest first, so the shards come out even."""
    paths = sorted(glob.glob(os.path.join(ROOT, "tests", "test_*.py")),
                   key=lambda path: os.path.getsize(path), reverse=True)
    return ["tests." + os.path.basename(path)[:-3] for path in paths]


def run(names, env):
    started = time.time()
    done = subprocess.run([sys.executable, "-W", "error::ResourceWarning", "-m", "unittest", *names],
                          cwd=ROOT, env=env, capture_output=True, text=True)
    return done.returncode, done.stdout + done.stderr, time.time() - started


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("only", nargs="*", help="test modules, e.g. tests.test_cues")
    parser.add_argument("--jobs", type=int, default=0, help="processes at once (default: cores, at most 8)")
    parser.add_argument("--serial", action="store_true", help="one process, the plain way")
    args = parser.parse_args()

    names = args.only or modules()
    env = dict(os.environ, PYTHONNOUSERSITE="1")
    # A stand-in controller a test leaves behind exits after two idle minutes, not the hour a real one waits.
    env.setdefault("VC_IDLE_EXIT", "120")
    started = time.time()
    if args.serial or len(names) <= 1:
        code, out, seconds = run(names, env)
        print(out)
    else:
        jobs = args.jobs or max(1, min(8, (os.cpu_count() or 2) - 1))
        shards = [[] for _ in range(min(jobs, len(names)))]
        for number, name in enumerate(names):
            shards[number % len(shards)].append(name)
        procs = []
        for shard in shards:
            procs.append(subprocess.Popen(
                [sys.executable, "-W", "error::ResourceWarning", "-m", "unittest", *shard],
                cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True))
        results = [proc.communicate()[0] for proc in procs]
        code = 0
        for proc, out in zip(procs, results):
            if proc.returncode:
                code = 1
            if proc.returncode or "FAILED" in out or "OK" not in out:
                print(out)
        seconds = time.time() - started
        totals = [int(line.split("Ran ")[1].split(" ")[0]) for line in "\n".join(results).splitlines()
                  if line.startswith("Ran ")]
        print("Ran %d tests in %d processes, %.1f s" % (sum(totals), len(shards), seconds))
    sys.exit(code)


if __name__ == "__main__":
    main()
