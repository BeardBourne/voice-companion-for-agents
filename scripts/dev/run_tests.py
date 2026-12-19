#!/usr/bin/env python3
"""Run the test modules in parallel: every module in its own process, the longest first.

Each test isolates itself (a temporary home, its own socket), so modules do not
see each other and can run at once. A pool of processes takes the modules one
after another, the longest first by the times saved in test_durations.json (a
new module by its size), so that a long module does not start last. The output
is merged into one summary; a failing module is shown whole.

  scripts/dev/run_tests.py --changed        the modules a change can affect (during work)
  scripts/dev/run_tests.py                  every test module (before a pin or a release)
  scripts/dev/run_tests.py tests.test_cues  only these modules
  scripts/dev/run_tests.py --jobs 4         fewer processes
  scripts/dev/run_tests.py --durations      how long each module took, the slowest first
  scripts/dev/run_tests.py tests.test_cues --slowest 10   the slowest tests of a module
  scripts/dev/run_tests.py --save-durations keep the module times, the order of the next runs
  scripts/dev/run_tests.py --serial         the old way, one process, for a flaky day

During work, run --changed; before a pin or a release, run everything.

--changed [BASE] takes the files changed since the merge base with BASE
(origin/main when not given), committed or not, and new files, and runs the
modules whose tests can reach one of them; it says what it picked and why. A
module's map follows what it imports, inside the package and the tests, in
functions too, the imports in the code it hands to a new Python, and the
package's programs started by their file name (controller.py, server.py). What
a test module reaches in another way, by starting a program, importing by name
or reading a file of the checkout, it names in REACHES = [...], as paths from the
top of the checkout ("." for all of it); one that does such a thing and names
nothing runs for every change. A changed file that is in no map runs everything:
this runner, a doc, a data file, a shell script, a file deleted or renamed.

A module that takes much longer than the others sets the time of the whole run:
split it, and save the times again after a full run.

The times are measured here, not by unittest, so that they work with the
system's Python 3.9 as well (unittest's own --durations needs 3.12).
"""
import argparse
import ast
import collections
import concurrent.futures
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
# The seconds each module took when last measured: the order the modules start in, the longest first.
DURATIONS = os.path.join(ROOT, "scripts", "dev", "test_durations.json")

# --- What this repository's tests need -------------------------------------------------------------
# The one part of this file that is not the same in the repositories that run their tests with it, the
# engine's and the agent add-on's: change anything else in both.
# Where a test finds what it imports: the folders the tests put on sys.path. The engine is the copy in vendor/.
SEARCH = ("tests", "", "vendor", "scripts", "scripts/dev")
# The packages: the folder of each, and where the absolute imports of its own modules are found.
PACKAGES = {"vc_agents/": ("", "vendor"), "vendor/voice_companion/": ("vendor",)}
# Set for every test process, unless it is set already. A stand-in controller a test leaves behind exits after two
# idle minutes, not the hour a real one waits.
ENVIRONMENT = {"VC_IDLE_EXIT": "120"}
# ---------------------------------------------------------------------------------------------------------


def modules():
    """Every test module, the longest first."""
    return longest_first(["tests." + os.path.basename(path)[:-3]
                          for path in glob.glob(os.path.join(ROOT, "tests", "test_*.py"))])


def known_durations():
    """The seconds each module took when they were last saved (--save-durations)."""
    try:
        with open(DURATIONS, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return {}


def longest_first(names):
    """The modules by their saved times, the longest first. A module with no time yet is guessed from its
    size, at the seconds a byte the others take."""
    known = known_durations()
    size = {name: os.path.getsize(os.path.join(ROOT, name.replace(".", os.sep) + ".py")) for name in names}
    timed = [name for name in names if name in known]
    rate = sum(known[name] for name in timed) / max(1, sum(size[name] for name in timed)) if timed else 1.0
    return sorted(names, key=lambda name: (-known.get(name, size[name] * rate), name))


def save_durations(results):
    """Keep the times of the modules that passed in this run, with the saved times of the others."""
    known = known_durations()
    for name, returncode, _out, seconds, _times in results:
        if returncode == 0:
            known[name] = round(seconds, 1)
    there = {"tests." + os.path.basename(path)[:-3] for path in glob.glob(os.path.join(ROOT, "tests", "test_*.py"))}
    with open(DURATIONS, "w", encoding="utf-8") as handle:
        json.dump({name: seconds for name, seconds in known.items() if name in there}, handle, indent=0,
                  sort_keys=True)
        handle.write("\n")
    print("Saved the times of the modules that passed in %s" % os.path.relpath(DURATIONS, ROOT))


def command(names, record):
    """The command that runs these modules in one process and writes each test's time into `record`."""
    return [sys.executable, "-W", "error::ResourceWarning", os.path.abspath(__file__),
            "--child", record, *names]


def child(record, names):
    """Run the modules as `python -m unittest NAMES` would, and keep how long each test took."""
    sys.path[0] = ROOT  # where `python -m unittest` run from the checkout looks first
    import unittest

    times = []

    class TimedResult(unittest.TextTestResult):
        def startTest(self, test):
            self._vc_started = time.perf_counter()
            super().startTest(test)

        def stopTest(self, test):
            super().stopTest(test)
            times.append((test.id(), time.perf_counter() - self._vc_started))

    program = unittest.main(module=None, argv=["python -m unittest", *names], exit=False,
                            testRunner=unittest.TextTestRunner(resultclass=TimedResult))
    with open(record, "w", encoding="utf-8") as handle:
        json.dump(times, handle)
    sys.exit(not program.result.wasSuccessful())


def run_one(name, env):
    """Run one module in its own process: (name, return code, output, seconds, test times)."""
    handle, record = tempfile.mkstemp(prefix="vc-test-times-", suffix=".json")
    os.close(handle)
    try:
        started = time.time()
        done = subprocess.run(command([name], record), cwd=ROOT, env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        seconds = time.time() - started
        try:
            with open(record, encoding="utf-8") as stream:
                times = json.load(stream)
        except (OSError, ValueError):
            times = []
    finally:
        os.unlink(record)
    return name, done.returncode, done.stdout, seconds, times


def ran(out):
    """How many tests a unittest output says it ran."""
    for line in out.splitlines():
        if line.startswith("Ran "):
            return int(line.split()[1])
    return 0


def print_durations(results, wall, jobs):
    print("\nModule times, the slowest first:")
    for name, _code, out, seconds, _times in sorted(results, key=lambda result: -result[3]):
        print("  %7.1f s  %4d tests  %s" % (seconds, ran(out), name))
    total = sum(result[3] for result in results)
    longest = max(result[3] for result in results)
    print("  %7.1f s  in all; %.1f s by the clock with %d processes, at best %.1f s "
          "(the longest module, or all of it spread evenly)" % (total, wall, jobs, max(longest, total / jobs)))


def print_slowest(results, count):
    tests = sorted(((seconds, test) for result in results for test, seconds in result[4]), reverse=True)
    print("\nThe %d slowest tests:" % min(count, len(tests)))
    for seconds, test in tests[:count]:
        print("  %6.2f s  %s" % (seconds, test))


# --- What a change can affect: --changed --------------------------------------------------------

RUNNER = "scripts/dev/run_tests.py"
# Words that mean a test file may reach code other than by importing it.
REACHING = re.compile(r"\b(subprocess|Popen|os\.system|os\.exec\w*|os\.spawn\w*|os\.posix_spawn\w*|pty|"
                      r"multiprocessing|importlib|__import__|runpy|exec)\b")
# Imports in the code a test hands to a new Python.
CODE_IMPORT = re.compile(r"\bfrom\s+([\w.]+)\s+import\s+\(?\s*(\w+(?:\s*,\s*\w+)*)|\bimport\s+([\w.]+(?:\s*,\s*[\w.]+)*)")
DOTTED = re.compile(r"^[A-Za-z_]\w*(\.[A-Za-z_]\w*)+$")


class Map:
    """The Python files of a checkout, and what each one reaches: what --changed picks by."""

    def __init__(self, root=None):
        self.root = root or ROOT
        self.files = set()      # every .py file, relative to the root, with "/"
        self.by_name = {}       # a file name: the .py files of that name
        for folder, dirs, names in os.walk(self.root):
            dirs[:] = [name for name in dirs if not name.startswith(".") and name != "__pycache__"]
            if os.path.abspath(folder) == os.path.abspath(self.root):
                # Other test processes make their throw-away homes under the checkout (tmp...); their
                # stand-in scripts come and go and are not part of the import map.
                dirs[:] = [name for name in dirs if not name.startswith("tmp")]
            for name in names:
                if name.endswith(".py"):
                    path = os.path.relpath(os.path.join(folder, name), self.root).replace(os.sep, "/")
                    self.files.add(path)
                    self.by_name.setdefault(name, set()).add(path)
        self._edges = {}

    def module_files(self, dotted, search):
        """The files importing `dotted` runs: the module and the packages above it."""
        found = set()
        parts = dotted.split(".")
        for base in search:
            for end in range(1, len(parts) + 1):
                stem = "/".join(([base] if base else []) + parts[:end])
                for candidate in (stem + ".py", stem + "/__init__.py"):
                    if candidate in self.files:
                        found.add(candidate)
        return found

    def edges(self, path):
        """What one file reaches: (the files, its REACHES or None, why it reaches everything or None)."""
        if path in self._edges:
            return self._edges[path]
        with open(os.path.join(self.root, path), encoding="utf-8") as handle:
            source = handle.read()
        tree = ast.parse(source, path)
        bases = next((bases for folder, bases in PACKAGES.items() if path.startswith(folder)), None)
        in_package = bases is not None
        search = bases if in_package else SEARCH
        package = os.path.dirname(path).replace("/", ".")  # a relative import is found from the file's own folder
        found = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    found |= self.module_files(alias.name, search)
            elif isinstance(node, ast.ImportFrom):
                base, where = node.module or "", search
                if node.level:
                    above = package.split(".")[:len(package.split(".")) - node.level + 1]
                    base, where = ".".join(above + ([node.module] if node.module else [])), ("",)
                if base:
                    found |= self.module_files(base, where)
                for alias in node.names:
                    found |= self.module_files(base + "." + alias.name if base else alias.name, where)
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                found |= self._strings(node.value, search, not in_package)
        declared, everything = None, None
        for node in tree.body:
            if isinstance(node, ast.Assign) and any(getattr(target, "id", None) == "REACHES"
                                                    for target in node.targets):
                declared = list(ast.literal_eval(node.value))
        if declared is not None:
            for entry in declared:
                entry = entry.strip("/")
                if entry in ("", "."):
                    everything = "%s names the whole checkout in REACHES" % path
                elif not os.path.exists(os.path.join(self.root, entry)):
                    everything = "%s names %s in REACHES, which is not there" % (path, entry)
                found |= {other for other in self.files if other == entry or other.startswith(entry + "/")}
        elif path.startswith("tests/") and (REACHING.search(source) or _names_the_checkout(tree)):
            everything = ("%s starts a program, imports by name or reads a file of the checkout, and names "
                          "nothing it reaches so in REACHES" % path)
        found.discard(path)
        self._edges[path] = (found, declared, everything)
        return self._edges[path]

    def _strings(self, text, search, code):
        found = set(self.by_name.get(text, ()))       # a program started by its file name: "controller.py"
        if DOTTED.match(text):                         # or by its module name: "-m", "voice_companion.say"
            found |= self.module_files(text, search)
        if code and "import" in text:                  # the code handed to a new Python
            for match in CODE_IMPORT.finditer(text):
                if match.group(1):
                    found |= self.module_files(match.group(1), search)
                    for name in match.group(2).split(","):
                        found |= self.module_files(match.group(1) + "." + name.strip(), search)
                else:
                    for name in match.group(3).split(","):
                        found |= self.module_files(name.strip(), search)
        return found

    def closure(self, path):
        """Every file `path` reaches, each with the file it is reached through (the nearest), and the
        reasons it reaches everything, if any."""
        through = {path: None}
        todo = collections.deque([path])
        everything = []
        while todo:
            current = todo.popleft()
            found, _declared, reason = self.edges(current)
            if reason:
                everything.append(reason)
            for other in sorted(found):
                if other not in through:
                    through[other] = current
                    todo.append(other)
        return through, everything


def _names_the_checkout(tree):
    """True when a test names a path of the checkout: ROOT or __file__ in anything but the line that
    defines ROOT and what puts folders on sys.path."""
    skip = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(getattr(target, "id", None) == "ROOT" for target in node.targets):
            skip.update(id(inner) for inner in ast.walk(node))
        elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
              and node.func.attr in ("insert", "append") and isinstance(node.func.value, ast.Attribute)
              and node.func.value.attr == "path"):
            skip.update(id(inner) for inner in ast.walk(node))
        elif isinstance(node, ast.Assign) and any(isinstance(target, ast.Subscript)
                                                  and isinstance(target.value, ast.Attribute)
                                                  and target.value.attr == "path" for target in node.targets):
            skip.update(id(inner) for inner in ast.walk(node))  # sys.path[:0] = [ROOT, ...]
    for node in ast.walk(tree):
        if id(node) not in skip and (isinstance(node, ast.Name) and node.id in ("ROOT", "__file__")
                                     or isinstance(node, ast.Attribute) and node.attr == "ROOT"):
            return True
    return False


def changed_files(base, root=None):
    """The files a change touches: committed since the merge base with `base`, changed and not committed,
    and new; a renamed file under both its names. RuntimeError when git cannot tell."""
    root = root or ROOT

    def git(*words):
        done = subprocess.run(["git", "-C", root, *words], capture_output=True, text=True)
        if done.returncode:
            raise RuntimeError("git %s: %s" % (" ".join(words), done.stderr.strip() or "failed"))
        return done.stdout

    try:
        since = git("merge-base", base, "HEAD").strip()
    except RuntimeError:
        since = git("rev-parse", "--verify", "--quiet", base + "^{commit}").strip()
    names = git("diff", "--name-only", "--no-renames", since).splitlines()
    names += git("ls-files", "--others", "--exclude-standard").splitlines()
    return sorted(set(name for name in names if name.strip()))


def pick(changed, root=None):
    """The test modules a change of these files can affect: (modules, why, everything).

    `why` gives each module picked the changed files it reaches, each with the files it reaches it
    through, or the reason it is always picked. `everything` gives each changed file no map knows, with
    why: then every module runs, and `modules` is all of them."""
    root = root or ROOT
    checkout = Map(root)
    tests = sorted(path for path in checkout.files if re.match(r"tests/test_\w+\.py$", path))
    closures = {path: checkout.closure(path) for path in tests}
    known = set()
    for through, _always in closures.values():
        known.update(through)
    durations = os.path.relpath(DURATIONS, ROOT).replace(os.sep, "/")
    relevant = [name for name in changed if name != durations]  # only orders the runs; no test reads it
    everything = {}
    for name in relevant:
        if name == RUNNER:
            everything[name] = "the test runner itself"
        elif name not in known:
            everything[name] = ("in no test's map: a file that is not Python, or Python that no test "
                                "imports, or one that is not there")
    why = {}
    for path in tests:
        through, always = closures[path]
        reasons = []
        for name in relevant:
            if name in through:
                chain, step = [], through[name]
                while step is not None and step != path:
                    chain.append(step)
                    step = through[step]
                reasons.append(name + (" through " + ", ".join(reversed(chain)) if chain else ""))
        if relevant and always:
            reasons.append("always: " + always[0])
        if reasons:
            why[path[:-3].replace("/", ".")] = reasons
    modules = ([path[:-3].replace("/", ".") for path in tests] if everything else sorted(why))
    return modules, why, everything


def picked(base):
    """The modules --changed runs, said with why; every module when git cannot tell what changed."""
    try:
        changed = changed_files(base)
    except RuntimeError as error:
        print("Cannot tell what changed since %s (%s): every module runs." % (base, error))
        return modules()
    print("Changed since %s, committed or not: %s" % (base, ", ".join(changed) if changed else "nothing"))
    names, why, everything = pick(changed)
    if everything:
        for name, reason in sorted(everything.items()):
            print("  %s is %s: every module runs." % (name, reason))
        return modules()
    total = len(glob.glob(os.path.join(ROOT, "tests", "test_*.py")))
    print("Picked %d of %d modules:" % (len(names), total))
    for name in names:
        print("  %s: %s" % (name, "; ".join(why[name])))
    return longest_first(names)


def process_environment(base, shared):
    """The environment of every test process: the caller's, what this repository's tests need, and two things in
    `shared`, the folder of the run.

    The lists of the Mac's voices are kept for the whole run in one file there (voices.kept_path): every test has a
    home of its own, and the first process of each would ask macOS again, most of a second every time. And a run that
    names no home (VC_HOME) gets an empty one there: a test makes a home for itself, and one that forgets must not
    write into the user's.
    """
    env = dict(base, PYTHONNOUSERSITE="1")
    for name, value in ENVIRONMENT.items():
        env.setdefault(name, value)
    env.setdefault("VC_SYSTEM_VOICES", os.path.join(shared, "system-voices.json"))
    if not env.get("VC_HOME"):
        env["VC_HOME"] = os.path.join(shared, "home")
        os.makedirs(env["VC_HOME"], exist_ok=True)
    return env


def main():
    if len(sys.argv) > 2 and sys.argv[1] == "--child":
        child(sys.argv[2], sys.argv[3:])
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("only", nargs="*", help="test modules, e.g. tests.test_cues")
    parser.add_argument("--changed", nargs="?", const="origin/main", metavar="BASE",
                        help="only the modules a change since BASE (default origin/main) can affect")
    parser.add_argument("--jobs", type=int, default=0, help="processes at once (default: cores, at most 8)")
    parser.add_argument("--serial", action="store_true", help="one process, the plain way")
    parser.add_argument("--durations", action="store_true", help="how long each module took, the slowest first")
    parser.add_argument("--slowest", type=int, default=0, metavar="N", help="the N slowest tests")
    parser.add_argument("--save-durations", action="store_true",
                        help="keep the module times of this run in %s, the order of the next runs"
                        % os.path.relpath(DURATIONS, ROOT))
    args = parser.parse_args()

    if args.changed and args.only:
        parser.error("--changed picks the modules itself; name modules or --changed, not both")
    if args.changed:
        names = picked(args.changed)
        if not names:
            print("Nothing to run.")
            sys.exit(0)
    else:
        names = longest_first(args.only) if args.only else modules()
    shared = tempfile.mkdtemp(prefix="vc-test-voices-")
    env = process_environment(os.environ, shared)
    started = time.time()
    try:
        if args.serial:
            code = subprocess.run([sys.executable, "-W", "error::ResourceWarning", "-m", "unittest", *names],
                                  cwd=ROOT, env=env).returncode
            sys.exit(code)
        jobs = max(1, min(len(names), args.jobs or min(8, (os.cpu_count() or 2) - 1)))
        with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as pool:
            results = list(pool.map(lambda name: run_one(name, env), names))
    finally:
        shutil.rmtree(shared, ignore_errors=True)
    seconds = time.time() - started
    code = 0
    for name, returncode, out, _seconds, _times in results:
        if returncode:
            code = 1
        if returncode or "FAILED" in out or "OK" not in out:
            print(out)
    if args.durations:
        print_durations(results, seconds, jobs)
    if args.slowest:
        print_slowest(results, args.slowest)
    if args.save_durations:
        save_durations(results)
    failed = [result[0] for result in results if result[1]]
    print("Ran %d tests in %d modules, %d processes at once, %.1f s%s"
          % (sum(ran(result[2]) for result in results), len(results), jobs, seconds,
             "; failed: " + " ".join(failed) if failed else ""))
    sys.exit(code)


if __name__ == "__main__":
    main()
